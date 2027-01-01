import ast
import copy
import json
import tempfile
import unittest
from pathlib import Path
from pydantic import ValidationError

from h3c_mcp.tools import StudioTools, Target, TimelineOperation
from h3c_mcp.tools import timeline as timeline_mod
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

    def test_upsert_audio_clip_that_plays_through_bridges_names_its_reader_feature(self):
        file_ref = {'filename': 'song.wav', 'subfolder': 'h3_api/audio', 'type': 'input'}
        added = self.tools.h3_timeline_edit(
            self.target, {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_clip={'file': file_ref, 'start': 0, 'source_start': 0, 'duration': 8})],
        )
        self.assertNotIn('audio-through-bridges-1', json.loads(added['document_json'])['timeline'].get('requires', []))
        slot = json.loads(added['document_json'])['timeline']['audio_clips'][-1]['slot']
        self.doc['timeline'] = json.loads(added['document_json'])['timeline']
        ticked = self.tools.h3_timeline_edit(
            self.target, {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_slot=slot, audio_clip={'through_bridges': True})],
        )
        saved = json.loads(ticked['document_json'])['timeline']
        self.assertIn('audio-through-bridges-1', saved['requires'])
        self.assertIs(next(c for c in saved['audio_clips'] if c['slot'] == slot)['through_bridges'], True)

    def test_upsert_audio_clip_mixing_fields_manage_audio_mix_1_and_validate(self):
        file_ref = {'filename': 'music.wav', 'subfolder': 'h3_api/audio', 'type': 'input'}
        added = self.tools.h3_timeline_edit(
            self.target, {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_clip={
                'file': file_ref, 'start': 0, 'source_start': 0, 'duration': 8,
                'gain_db': -12, 'fade_in_sec': 0.5, 'fade_out_sec': 1.5, 'muted': False, 'solo': True,
            })],
        )
        saved = json.loads(added['document_json'])['timeline']
        self.assertIn('audio-mix-1', saved['requires'])
        clip = saved['audio_clips'][-1]
        self.assertEqual(clip['gain_db'], -12.0)
        self.assertEqual(clip['fade_in_sec'], 0.5)
        self.assertEqual(clip['fade_out_sec'], 1.5)
        self.assertNotIn('muted', clip)
        self.assertIs(clip['solo'], True)

        # Resetting mixing fields back to defaults prunes audio-mix-1
        self.doc['timeline'] = saved
        reset = self.tools.h3_timeline_edit(
            self.target, {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_slot=clip['slot'], audio_clip={
                'gain_db': 0, 'fade_in_sec': 0, 'fade_out_sec': 0, 'solo': False,
            })],
        )
        saved_reset = json.loads(reset['document_json'])['timeline']
        self.assertNotIn('audio-mix-1', saved_reset.get('requires', []))

        # Reject invalid gain_db and excessive fades
        self.doc['timeline'] = saved_reset
        with self.assertRaises(StudioError) as ctx_gain:
            self.tools.h3_timeline_edit(
                self.target, {'project': 3, 'snapshot': 1},
                [TimelineOperation(op='upsert_audio_clip', audio_slot=clip['slot'], audio_clip={'gain_db': 30})],
            )
        self.assertEqual(ctx_gain.exception.code, 'invalid_arguments')

        with self.assertRaises(StudioError) as ctx_fade:
            self.tools.h3_timeline_edit(
                self.target, {'project': 3, 'snapshot': 1},
                [TimelineOperation(op='upsert_audio_clip', audio_slot=clip['slot'], audio_clip={'fade_in_sec': 5, 'fade_out_sec': 4})],
            )
        self.assertEqual(ctx_fade.exception.code, 'invalid_arguments')

        # Volume keyframes: sort, normalize, manage audio-mix-1, and reject invalid entries
        kf_res = self.tools.h3_timeline_edit(
            self.target, {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_slot=clip['slot'], audio_clip={
                'volume_keyframes': [
                    {'t_sec': 5.0, 'gain_db': -12.0},
                    {'t_sec': 1.0, 'gain_db': 0.0},
                    {'t_sec': 6.5, 'gain_db': -12.0},
                ],
            })],
        )
        saved_kf = json.loads(kf_res['document_json'])['timeline']
        self.assertIn('audio-mix-1', saved_kf['requires'])
        kf_clip = next(c for c in saved_kf['audio_clips'] if c['slot'] == clip['slot'])
        self.assertEqual(kf_clip['volume_keyframes'], [
            {'t_sec': 1.0, 'gain_db': 0.0},
            {'t_sec': 5.0, 'gain_db': -12.0},
            {'t_sec': 6.5, 'gain_db': -12.0},
        ])

        self.doc['timeline'] = saved_kf
        for bad_kfs in (
            [{'t_sec': -0.5, 'gain_db': 0.0}],
            [{'t_sec': 9.0, 'gain_db': 0.0}],
            [{'t_sec': 2.0, 'gain_db': -65.0}],
            [{'t_sec': 2.0, 'gain_db': 25.0}],
            [{'t_sec': float('nan'), 'gain_db': 0.0}],
            [{'t_sec': 0.0, 'gain_db': 0.0}] * 257,
            'not-a-list',
        ):
            with self.assertRaises(StudioError) as ctx_kf:
                self.tools.h3_timeline_edit(
                    self.target, {'project': 4, 'snapshot': 1},
                    [TimelineOperation(op='upsert_audio_clip', audio_slot=clip['slot'], audio_clip={'volume_keyframes': bad_kfs})],
                )
            self.assertEqual(ctx_kf.exception.code, 'invalid_arguments')

        # 24fps fractional duration (16/24 = 0.666666...) must not round t_sec above duration
        dur_16f = 16 / 24.0
        frac_res = self.tools.h3_timeline_edit(
            self.target, {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_slot=clip['slot'], audio_clip={
                'duration': dur_16f,
                'volume_keyframes': [{'t_sec': dur_16f, 'gain_db': -6.0}],
            })],
        )
        saved_frac = json.loads(frac_res['document_json'])['timeline']
        frac_clip = next(c for c in saved_frac['audio_clips'] if c['slot'] == clip['slot'])
        self.assertLessEqual(frac_clip['volume_keyframes'][0]['t_sec'], dur_16f)

        # Clearing volume_keyframes omits the key and removes audio-mix-1
        self.doc['timeline'] = saved_frac
        clear_kf = self.tools.h3_timeline_edit(
            self.target, {'project': 5, 'snapshot': 1},
            [TimelineOperation(op='upsert_audio_clip', audio_slot=clip['slot'], audio_clip={'volume_keyframes': []})],
        )
        saved_clear = json.loads(clear_kf['document_json'])['timeline']
        self.assertNotIn('audio-mix-1', saved_clear.get('requires', []))
        cleared_clip = next(c for c in saved_clear['audio_clips'] if c['slot'] == clip['slot'])
        self.assertNotIn('volume_keyframes', cleared_clip)

    def test_upsert_box_disabled_manages_clip_edits_and_validates(self):
        dis_res = self.tools.h3_timeline_edit(
            self.target, {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b1', box={'disabled': True})],
        )
        saved_dis = json.loads(dis_res['document_json'])['timeline']
        self.assertIs(saved_dis['boxes'][0]['disabled'], True)
        self.assertIn('clip-edits-1', saved_dis['requires'])

        self.doc['timeline'] = saved_dis
        en_res = self.tools.h3_timeline_edit(
            self.target, {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b1', box={'disabled': False})],
        )
        saved_en = json.loads(en_res['document_json'])['timeline']
        self.assertNotIn('disabled', saved_en['boxes'][0])
        self.assertNotIn('clip-edits-1', saved_en.get('requires') or [])

        self.doc['timeline'] = saved_en
        with self.assertRaises(StudioError) as err_dis_type:
            self.tools.h3_timeline_edit(
                self.target, {'project': 3, 'snapshot': 1},
                [TimelineOperation(op='upsert_box', box_id='b1', box={'disabled': 'yes'})],
            )
        self.assertEqual(err_dis_type.exception.code, 'invalid_arguments')

    def test_upsert_box_color_round_trip_and_validation(self):
        # Enrich b1 with authored fields that must survive setting and clearing box.color untouched.
        self.doc['timeline']['boxes'][0].update({
            'beat': 'Opening beat',
            'memory': 'scene',
            'cut': True,
            'x_custom': {'keep': True},
        })
        before_box = dict(self.doc['timeline']['boxes'][0])

        # 1. Set lowercase/padded #RRGGBB -> normalized to uppercase #RRGGBB; other fields & requires unchanged.
        set_res = self.tools.h3_timeline_edit(
            self.target, {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b1', box={'color': ' #4ea1f3 '})],
        )
        saved_set = json.loads(set_res['document_json'])['timeline']
        self.assertEqual(saved_set['boxes'][0]['color'], '#4EA1F3')
        self.assertEqual({k: v for k, v in saved_set['boxes'][0].items() if k != 'color'}, before_box)
        self.assertNotIn('clip-edits-1', saved_set.get('requires') or [])

        # 2. Updating another field without mentioning color preserves existing box.color.
        self.doc['timeline'] = saved_set
        keep_res = self.tools.h3_timeline_edit(
            self.target, {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b1', box={'beat': 'Revised beat'})],
        )
        saved_keep = json.loads(keep_res['document_json'])['timeline']
        self.assertEqual(saved_keep['boxes'][0]['color'], '#4EA1F3')
        self.assertEqual(saved_keep['boxes'][0]['beat'], 'Revised beat')
        before_box['beat'] = 'Revised beat'

        # 3. Clear with empty string -> strips color key without disturbing other fields.
        self.doc['timeline'] = saved_keep
        clear_empty = self.tools.h3_timeline_edit(
            self.target, {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b1', box={'color': ''})],
        )
        saved_empty = json.loads(clear_empty['document_json'])['timeline']
        self.assertNotIn('color', saved_empty['boxes'][0])
        self.assertEqual(saved_empty['boxes'][0], before_box)

        # 4. Set again and clear with null -> strips color key without disturbing other fields.
        self.doc['timeline'] = saved_empty
        set_again = self.tools.h3_timeline_edit(
            self.target, {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b1', box={'color': '#e0605a'})],
        )
        self.doc['timeline'] = json.loads(set_again['document_json'])['timeline']
        self.assertEqual(self.doc['timeline']['boxes'][0]['color'], '#E0605A')

        clear_null = self.tools.h3_timeline_edit(
            self.target, {'project': 5, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b1', box={'color': None})],
        )
        saved_null = json.loads(clear_null['document_json'])['timeline']
        self.assertNotIn('color', saved_null['boxes'][0])
        self.assertEqual(saved_null['boxes'][0], before_box)

        # 5. Insert a new box with valid color and another with blank color.
        self.doc['timeline'] = saved_null
        ins_res = self.tools.h3_timeline_edit(
            self.target, {'project': 6, 'snapshot': 1},
            [
                TimelineOperation(op='upsert_box', box_id='b2', box={'frames': 48, 'prompt': 'Second', 'color': '#52c48a'}),
                TimelineOperation(op='upsert_box', box_id='b3', box={'frames': 48, 'prompt': 'Third', 'color': '   '}),
            ],
        )
        saved_ins = json.loads(ins_res['document_json'])['timeline']
        self.assertEqual(saved_ins['boxes'][1]['color'], '#52C48A')
        self.assertNotIn('color', saved_ins['boxes'][2])

        # 6. Invalid color values fail with invalid_arguments before saving.
        self.doc['timeline'] = saved_ins
        for bad in ('red', '#4ea', '#4EA1F3FF', '#GGGGGG', '4EA1F3', 123, True):
            with self.subTest(bad=bad):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(
                        self.target, {'project': 7, 'snapshot': 1},
                        [TimelineOperation(op='upsert_box', box_id='b1', box={'color': bad})],
                    )
                self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_retime_box_manages_clip_edits_and_validates(self):
        # Set speed, reverse, and audio_pitch_preserve
        res = self.tools.h3_timeline_edit(
            self.target, {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='retime_box', box_id='b1', speed=0.5, reverse=True, audio_pitch_preserve=False)],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertIn('clip-edits-1', saved['requires'])
        self.assertEqual(saved['boxes'][0]['speed'], 0.5)
        self.assertIs(saved['boxes'][0]['reverse'], True)
        self.assertIs(saved['boxes'][0]['audio_pitch_preserve'], False)
        self.assertEqual(res['applied_operations'], ['retime_box:b1'])

        # Resetting omits default fields AND strips clip-edits-1 when no other clip edits remain
        self.doc['timeline'] = saved
        reset = self.tools.h3_timeline_edit(
            self.target, {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='retime_box', box_id='b1', reset_retime=True)],
        )
        saved_reset = json.loads(reset['document_json'])['timeline']
        self.assertNotIn('speed', saved_reset['boxes'][0])
        self.assertNotIn('reverse', saved_reset['boxes'][0])
        self.assertNotIn('audio_pitch_preserve', saved_reset['boxes'][0])
        self.assertNotIn('clip-edits-1', saved_reset.get('requires') or [])

        # Item 14: audio_pitch_preserve=False at speed=1.0 is dropped
        self.doc['timeline'] = saved_reset
        rev_only = self.tools.h3_timeline_edit(
            self.target, {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='retime_box', box_id='b1', speed=1.0, reverse=True, audio_pitch_preserve=False)],
        )
        saved_rev_only = json.loads(rev_only['document_json'])['timeline']
        self.assertIs(saved_rev_only['boxes'][0]['reverse'], True)
        self.assertNotIn('audio_pitch_preserve', saved_rev_only['boxes'][0])

        # Item 12: upsert_box rejects invalid speed/reverse/audio_pitch_preserve and freeze+retime
        self.doc['timeline'] = saved_reset
        with self.assertRaises(StudioError) as err_up_spd:
            self.tools.h3_timeline_edit(
                self.target, {'project': 4, 'snapshot': 1},
                [TimelineOperation(op='upsert_box', box={'id': 'b1', 'frames': 48, 'prompt': 'A', 'speed': 10.0})],
            )
        self.assertEqual(err_up_spd.exception.code, 'invalid_arguments')

        with self.assertRaises(StudioError) as err_up_frz:
            self.tools.h3_timeline_edit(
                self.target, {'project': 4, 'snapshot': 1},
                [TimelineOperation(op='upsert_box', box={
                    'id': 'b1', 'frames': 48, 'prompt': 'A', 'speed': 0.5,
                    'freeze': {'source_take': '2026-01-01T00:00:00', 'source_frame': 0, 'frames': 24},
                })],
            )
        self.assertEqual(err_up_frz.exception.code, 'invalid_arguments')

        # Item 6: split_box on 0.5x and reversed clip in tracks mode keeps non-overlapping start positions
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['clip-edits-1', 'timeline-tracks-1'],
            'tracks': [{'id': 't1', 'name': 'V1', 'type': 'video'}],
            'boxes': [
                {'id': 'b1', 'track': 't1', 'start': 0, 'frames': 48, 'exact': True, 'speed': 0.5, 'reverse': True, 'prompt': 'Slow rev'},
            ],
        }
        split_res = self.tools.h3_timeline_edit(
            self.target, {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_r', frame=20)],
        )
        split_tl = json.loads(split_res['document_json'])['timeline']
        self.assertEqual(len(split_tl['boxes']), 2)
        left_b, right_b = split_tl['boxes']
        # Reversed at 0.5x: visible offset 20 = 10 source frames from end (48 - 10 = 38).
        # Left plays [38, 48) (10 src -> 20 vis), right plays [0, 38) (38 src -> 76 vis) starting at 20.
        self.assertEqual(left_b['trim_in'], 38)
        self.assertEqual(right_b['trim_out'], 38)
        self.assertEqual(right_b['start'], 20)
        self.assertEqual(right_b['speed'], 0.5)
        self.assertIs(right_b['reverse'], True)

        # Reject out-of-range speed and freeze clips
        self.doc['timeline'] = saved_reset
        with self.assertRaises(StudioError) as err_spd:
            self.tools.h3_timeline_edit(
                self.target, {'project': 5, 'snapshot': 1},
                [TimelineOperation(op='retime_box', box_id='b1', speed=5.0)],
            )
        self.assertEqual(err_spd.exception.code, 'invalid_arguments')

        self.doc['timeline']['boxes'][0]['freeze'] = {'source_take': '2026-01-01T00:00:00', 'source_frame': 0, 'frames': 24}
        with self.assertRaises(StudioError) as err_frz:
            self.tools.h3_timeline_edit(
                self.target, {'project': 5, 'snapshot': 1},
                [TimelineOperation(op='retime_box', box_id='b1', speed=0.5)],
            )
        self.assertEqual(err_frz.exception.code, 'invalid_arguments')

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

    def test_cast_and_story_operations_full_lifecycle_and_seed_preservation(self):
        # Add a second clip with explicit memory='off' so we verify memory promotion rules too.
        self.doc['timeline']['boxes'].append({'id': 'b2', 'frames': 68, 'seed': 42, 'prompt': 'Hall', 'memory': 'off'})
        self.doc['timeline']['boxes'][0]['memory'] = 'scene'

        ops = [
            TimelineOperation(
                op='set_story',
                story_patch={
                    'title': 'POC Monster',
                    'premise': 'A loopable video showcasing a futuristic biomech monster.',
                    'rules': 'Slow macro orbit.',
                    'format': 'Sci-Fi Loop',
                    'total_seconds': 24,
                    'pacing': 'slow',
                    'clip_count': 3,
                    'dialogue_mode': 'none',
                    'dialogue_language': 'en',
                    'audio_mood': 'sub-bass drone',
                    'prompt_detail': 'advanced',
                    'continuity_notes': 'Keep floor reflections consistent.',
                    'idea_images': [{'filename': 'mood.png'}],
                },
            ),
            TimelineOperation(op='set_bible_style', style_look='Clean clinical sci-fi cinematography, crisp shallow focus'),
            TimelineOperation(
                op='upsert_cast_entity',
                name='Biomech Monster',
                kind='character',
                description='Sleek obsidian biomechanical creature with glowing amber vents',
                voice='Low metallic sub-harmonic growl',
                pictures=['image1'],
                looks=[{'from': 'b2', 'description': 'Vents flared bright white during surge'}],
            ),
            TimelineOperation(
                op='upsert_cast_entity',
                name='Flooded Containment Hall',
                kind='place',
                description='Circular dark steel chamber with shallow mirrored water',
            ),
            TimelineOperation(
                op='upsert_cast_entity',
                name='Energy Core',
                kind='prop',
                description='Floating translucent power cell',
            ),
            TimelineOperation(op='set_box_cast', box_id='b1', cast={'<Subject 1>': 'e1', '<Subject 2>': 'e2'}),
            TimelineOperation(op='set_box_schedule', box_id='b1', schedule={'entities': ['e1', 'e3', 'e1'], 'place': 'e2'}),
            # b2 has explicit memory='off' -> must NOT be overridden to 'cast'.
            TimelineOperation(op='set_box_cast', box_id='b2', cast={'<Subject 1>': 'e1'}),
        ]
        res = self.tools.h3_timeline_edit(self.target, {'project': 1, 'snapshot': 1}, ops)
        self.assertEqual(res['revision']['project'], 2)
        self.assertEqual(res['applied_operations'], [
            'set_story',
            'set_bible_style',
            'upsert_cast_entity:e1',
            'upsert_cast_entity:e2',
            'upsert_cast_entity:e3',
            'set_box_cast:b1',
            'set_box_schedule:b1',
            'set_box_cast:b2',
        ])

        saved = json.loads(res['document_json'])
        tl = saved['timeline']
        self.assertEqual(tl['boxes'][0]['seed'], 18446744073709551615)
        self.assertEqual(tl['story']['title'], 'POC Monster')
        self.assertEqual(tl['story']['total_seconds'], 24)
        self.assertEqual(tl['story']['pacing'], 'slow')
        self.assertEqual(tl['story']['clip_count'], 3)
        self.assertEqual(tl['story']['dialogue_mode'], 'none')
        self.assertEqual(tl['story']['prompt_detail'], 'advanced')
        self.assertEqual(tl['bible']['next'], 4)
        self.assertEqual(tl['bible']['style'], {'look': 'Clean clinical sci-fi cinematography, crisp shallow focus'})
        by_eid = {e['id']: e for e in tl['bible']['entities']}
        self.assertEqual(by_eid['e1']['name'], 'Biomech Monster')
        self.assertEqual(by_eid['e1']['pictures'], ['image1'])
        self.assertEqual(by_eid['e1']['looks'][0]['from'], 'b2')
        self.assertEqual(by_eid['e2']['kind'], 'place')
        self.assertEqual(by_eid['e2']['pictures'], [])
        self.assertEqual(by_eid['e3']['kind'], 'prop')

        boxes = {b['id']: b for b in tl['boxes']}
        self.assertEqual(boxes['b1']['cast'], {'<Subject 1>': 'e1', '<Subject 2>': 'e2'})
        self.assertEqual(boxes['b1']['schedule'], {'entities': ['e1', 'e3'], 'place': 'e2'})
        self.assertEqual(boxes['b1']['memory'], 'cast')
        self.assertEqual(boxes['b2']['memory'], 'off')

        # Update existing entity by case-insensitive name (preserves pictures, looks, voice, pins) and merge cast + patch story.
        self.doc['timeline']['bible']['entities'][0]['pins'] = [{'box': 'b1', 'frame': 12}]
        self.doc['timeline']['bible']['entities'][0]['voice_clip'] = 'audio4'
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [
                TimelineOperation(
                    op='upsert_cast_entity',
                    name='biomech monster',
                    description='Updated biomech description',
                ),
                TimelineOperation(op='set_box_cast', box_id='b1', cast={'<Subject 3>': 'e3'}, merge=True),
                TimelineOperation(op='set_story', story_patch={'pacing': 'balanced'}),
            ],
        )
        saved2 = json.loads(res2['document_json'])
        e1_updated = next(e for e in saved2['timeline']['bible']['entities'] if e['id'] == 'e1')
        self.assertEqual(e1_updated['description'], 'Updated biomech description')
        self.assertEqual(e1_updated['pictures'], ['image1'])
        self.assertEqual(e1_updated['voice'], 'Low metallic sub-harmonic growl')
        self.assertEqual(e1_updated['voice_clip'], 'audio4')
        self.assertEqual(e1_updated['looks'][0]['from'], 'b2')
        self.assertEqual(e1_updated['pins'], [{'box': 'b1', 'frame': 12}])
        self.assertEqual(saved2['timeline']['boxes'][0]['cast'], {
            '<Subject 1>': 'e1', '<Subject 2>': 'e2', '<Subject 3>': 'e3',
        })
        self.assertEqual(saved2['timeline']['story']['pacing'], 'balanced')
        self.assertEqual(saved2['timeline']['story']['total_seconds'], 24)

        # Changing a character entity's kind away from 'character' drops its voice_clip (matching story_bible.py).
        res_kind = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='upsert_cast_entity', entity_id='e1', kind='prop')],
        )
        saved_kind = json.loads(res_kind['document_json'])
        e1_prop = next(e for e in saved_kind['timeline']['bible']['entities'] if e['id'] == 'e1')
        self.assertEqual(e1_prop['kind'], 'prop')
        self.assertNotIn('voice_clip', e1_prop)

        # Remove Cast entities (one by entity_id, one by case-insensitive name) -> cleans box.cast & box.schedule.
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 4, 'snapshot': 1},
            [
                TimelineOperation(op='remove_cast_entity', entity_id='e2'),
                TimelineOperation(op='remove_cast_entity', name='ENERGY CORE'),
                TimelineOperation(op='set_box_schedule', box_id='b2', schedule=None),
            ],
        )
        saved3 = json.loads(res3['document_json'])
        self.assertEqual([e['id'] for e in saved3['timeline']['bible']['entities']], ['e1'])
        b1_after = saved3['timeline']['boxes'][0]
        self.assertEqual(b1_after['cast'], {'<Subject 1>': 'e1'})
        self.assertEqual(b1_after['schedule'], {'entities': ['e1'], 'place': None})

    def test_cast_and_story_operation_validation_errors(self):
        # Populate one valid entity e1 first for reference tests.
        self.doc['timeline']['bible'] = {
            'entities': [{'id': 'e1', 'kind': 'character', 'name': 'Mara', 'pictures': [], 'description': '', 'looks': []}],
            'next': 2,
        }
        bad_ops = [
            TimelineOperation(op='upsert_cast_entity'),
            TimelineOperation(op='upsert_cast_entity', entity_id='bad_id', name='X'),
            TimelineOperation(op='upsert_cast_entity', name='X', pictures=['not_an_image']),
            TimelineOperation(op='upsert_cast_entity', name='X', looks=[{'from': 'b1', 'description': 'a'}, {'from': 'b1', 'description': 'b'}]),
            TimelineOperation(op='remove_cast_entity', entity_id='e99'),
            TimelineOperation(op='set_bible_style'),
            TimelineOperation(op='set_box_cast', box_id='b1', cast={'<Subject 1>': 'e99'}),
            TimelineOperation(op='set_box_schedule', box_id='b1', schedule={'entities': ['e99'], 'place': None}),
            TimelineOperation(op='set_box_schedule', box_id='b1', schedule={'entity': ['e1']}),
            TimelineOperation(op='set_story', story_patch={'unknown_key': 1}),
            TimelineOperation(op='set_story', story_patch={'total_seconds': 999}),
            TimelineOperation(op='set_story', story_patch={'pacing': 'warp_speed'}),
            TimelineOperation(op='set_story', story_patch={'clip_count': 101}),
            TimelineOperation(op='set_story', story_patch={'dialogue_mode': 'opera'}),
            TimelineOperation(op='set_story', story_patch={'prompt_detail': 'ultra'}),
            TimelineOperation(op='set_story', story_patch={'idea_images': ['not-a-dict.png']}),
        ]
        for bad_op in bad_ops:
            with self.subTest(op=bad_op.op, bad_op=bad_op.model_dump(exclude_none=True)):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(self.target, copy.deepcopy(self.rev), [bad_op])
                self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_upsert_and_remove_bridge_insert_flf2va_edit_and_requires(self):
        self.doc['timeline']['boxes'].append({'id': 'b2', 'frames': 68, 'seed': 42, 'cut': True, 'prompt': 'Kitchen'})
        self.doc['timeline']['boxes'].append({'id': 'b3', 'frames': 68, 'seed': 99, 'cut': True, 'prompt': 'Roof'})

        # 1. Pure legacy insert bridge omits join-bridges-1 from requires and preserves uint64 seeds.
        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(
                op='upsert_bridge',
                box_id='b2',
                bridge_mode='insert',
                bridge_frames=29,
                seed='18446744073709551611',
                bridge_prompt='Smooth dolly push across the corridor.',
            )],
        )
        self.assertEqual(res1['applied_operations'], ['upsert_bridge:b2'])
        saved1 = json.loads(res1['document_json'])
        self.assertNotIn('requires', saved1['timeline'])
        self.assertEqual(saved1['timeline']['boxes'][0]['seed'], 18446744073709551615)
        self.assertEqual(len(saved1['timeline']['bridges']), 1)
        br1 = saved1['timeline']['bridges'][0]
        self.assertEqual(br1['before'], 'b2')
        self.assertEqual(br1['mode'], 'insert')
        self.assertEqual(br1['frames'], 29)
        self.assertEqual(br1['seed'], 18446744073709551611)
        self.assertEqual(br1['prompt'], 'Smooth dolly push across the corridor.')
        self.assertNotIn('seam_mode', br1)
        self.assertNotIn('audio_mode', br1)
        self.assertNotIn('bypass', br1)

        # 2. Switch b2 to flf2va via box_index with camera + seam_mode -> injects join-bridges-1.
        cam = {
            'movement_id': 'move-whip-pan',
            'variant_id': 'whip-right',
            'movement': 'Whip-pan',
            'direction': 'right',
            'speed': 'fast',
            'amplitude': 'large',
        }
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(
                op='upsert_bridge',
                box_index=1,
                bridge_mode='flf2va',
                bridge_frames=37,
                bridge_camera=cam,
                seam_mode='motion_blur',
                bridge_prompt='Continuous whip-pan right from neon bar into warm kitchen.',
            )],
        )
        saved2 = json.loads(res2['document_json'])
        self.assertIn('join-bridges-1', saved2['timeline']['requires'])
        self.assertEqual(len(saved2['timeline']['bridges']), 1)
        br2 = saved2['timeline']['bridges'][0]
        self.assertEqual(br2['mode'], 'flf2va')
        self.assertEqual(br2['frames'], 37)
        self.assertEqual(br2['camera'], cam)
        self.assertEqual(br2['seam_mode'], 'motion_blur')
        self.assertEqual(br2['seed'], 18446744073709551611)
        self.assertNotIn('left', br2)
        self.assertNotIn('right', br2)
        self.assertNotIn('audio_mode', br2)

        # 3. Switch b2 to zero-time edit bridge with left/right, audio_mode, bypass=True (drops frames).
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(
                op='upsert_bridge',
                box_id='b2',
                bridge_mode='edit',
                left_frames=18,
                right_frames=19,
                seam_mode='rack_focus',
                bridge_audio_mode='keep_original',
                bypass=True,
            )],
        )
        saved3 = json.loads(res3['document_json'])
        br3 = saved3['timeline']['bridges'][0]
        self.assertEqual(br3['mode'], 'edit')
        self.assertEqual(br3['left'], 18)
        self.assertEqual(br3['right'], 19)
        self.assertEqual(br3['seam_mode'], 'rack_focus')
        self.assertEqual(br3['audio_mode'], 'keep_original')
        self.assertIs(br3['bypass'], True)
        self.assertEqual(br3['camera'], cam)
        self.assertNotIn('frames', br3)
        self.assertIn('join-bridges-1', saved3['timeline']['requires'])

        # 4. Shorthand bridge dict merged with explicit overrides (also add insert bridge with bypass=True on b3).
        res4 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 4, 'snapshot': 1},
            [
                TimelineOperation(
                    op='upsert_bridge',
                    bridge={'before': 'b2', 'audio_mode': 'regenerate', 'seam_mode': 'foreground_pass'},
                    bridge_camera={
                        'movement_id': '  move-whip-pan  ',
                        'variant_id': '  whip-right  ',
                        'movement': '  Whip-pan  ',
                        'direction': '  right  ',
                        'speed': ' fast ',
                        'amplitude': ' large ',
                    },
                    bypass=False,
                ),
                TimelineOperation(
                    op='upsert_bridge',
                    box_id='b3',
                    bridge_mode='insert',
                    bridge_frames=12,
                    bypass=True,
                ),
            ],
        )
        saved4 = json.loads(res4['document_json'])
        by_before4 = {b['before']: b for b in saved4['timeline']['bridges']}
        self.assertEqual(by_before4['b2']['audio_mode'], 'regenerate')
        self.assertEqual(by_before4['b2']['seam_mode'], 'foreground_pass')
        self.assertEqual(by_before4['b2']['camera'], {
            'movement_id': 'move-whip-pan',
            'variant_id': 'whip-right',
            'movement': 'Whip-pan',
            'direction': 'right',
            'speed': 'fast',
            'amplitude': 'large',
        })
        self.assertIs(by_before4['b2'].get('bypass', False), False)
        self.assertIs(by_before4['b3']['bypass'], True)
        self.assertIn('join-bridges-1', saved4['timeline']['requires'])

        # 5. remove_bridge removes target bridges cleanly while leaving cut=True intact.
        res5 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 5, 'snapshot': 1},
            [
                TimelineOperation(op='remove_bridge', box_id='b2'),
                TimelineOperation(op='remove_bridge', box_index=2),
            ],
        )
        self.assertEqual(res5['applied_operations'], ['remove_bridge:b2', 'remove_bridge:b3'])
        saved5 = json.loads(res5['document_json'])
        self.assertEqual(saved5['timeline']['bridges'], [])
        boxes5 = {b['id']: b for b in saved5['timeline']['boxes']}
        self.assertTrue(boxes5['b2']['cut'])
        self.assertTrue(boxes5['b3']['cut'])
        self.assertNotIn('join-bridges-1', saved5['timeline'].get('requires', []))

    def test_upsert_and_remove_bridge_validation_errors(self):
        self.doc['timeline']['boxes'] = [
            {'id': 'b1', 'frames': 90, 'seed': 1, 'prompt': 'A'},
            {'id': 'b2', 'frames': 68, 'seed': 2, 'cut': False, 'prompt': 'B continuing'},
            {'id': 'b3', 'frames': 20, 'exact': True, 'seed': 3, 'cut': True, 'loop_to_start': True, 'prompt': 'C looped'},
        ]

        # Reject retired/invented anchor_mode at the Pydantic model level.
        with self.assertRaises(ValidationError):
            TimelineOperation(op='upsert_bridge', box_id='b3', anchor_mode='strict')

        bad_ops = [
            # Missing target
            TimelineOperation(op='upsert_bridge', bridge_mode='flf2va', bridge_frames=37),
            # Box 0 has no predecessor
            TimelineOperation(op='upsert_bridge', box_id='b1', bridge_mode='insert', bridge_frames=29),
            # Continuing box (cut=False) cannot host a bridge
            TimelineOperation(op='upsert_bridge', box_id='b2', bridge_mode='edit', left_frames=18, right_frames=19),
            # Invalid insert preset length
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='insert', bridge_frames=20),
            # flf2va out of 10..120 range
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_frames=9),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_frames=121),
            # Mismatched bridge_frames on edit
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='edit', bridge_frames=37),
            # Mismatched left/right on insert and flf2va
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='insert', left_frames=10, right_frames=10),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', left_frames=10, right_frames=10),
            # seam_mode forbidden on insert
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='insert', bridge_frames=29, seam_mode='motion_blur'),
            # keep_original audio_mode forbidden on insert and flf2va
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='insert', bridge_frames=29, bridge_audio_mode='keep_original'),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_frames=37, bridge_audio_mode='keep_original'),
            # edit bounds: left < 1, total < 10, total > 120
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='edit', left_frames=0, right_frames=15),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='edit', left_frames=5, right_frames=4),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='edit', left_frames=60, right_frames=61),
            # edit leaving < 2 surviving frames on loop_to_start final clip (20 - 19 = 1 < 2)
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='edit', left_frames=10, right_frames=19),
            # Unknown field in shorthand bridge dict (e.g. anchor_mode)
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge={'mode': 'edit', 'left': 10, 'right': 10, 'anchor_mode': 'edge'}),
            # Invalid camera object (unknown key, bad speed, empty movement, variant_id without movement_id)
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_camera={'movement': 'pan', 'bogus': 1}),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_camera={'movement': 'pan', 'speed': 'warp'}),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_camera={'direction': 'left'}),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_camera={'movement': '   '}),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_camera={'movement': 'Whip-pan', 'variant_id': 'whip-right'}),
            TimelineOperation(op='upsert_bridge', box_id='b3', bridge_mode='flf2va', bridge_camera={'movement_id': '   ', 'variant_id': 'whip-right', 'movement': 'Whip-pan'}),
            # remove_bridge missing target or nonexistent bridge
            TimelineOperation(op='remove_bridge'),
            TimelineOperation(op='remove_bridge', box_id='b3'),
        ]
        for bad_op in bad_ops:
            with self.subTest(op=bad_op.op, bad_op=bad_op.model_dump(exclude_none=True)):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(self.target, copy.deepcopy(self.rev), [bad_op])
                self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_set_patch_and_detach_prompt_spec_manage_requires_flag(self):
        self.doc['timeline']['boxes'][0]['layers'] = [{'id': 'l2', 'seed': 7, 'prompt': 'Alt compiled'}]
        spec = {
            'version': 1,
            'advanced': True,
            'mode': 'auto',
            'summary': '<Subject 1> crosses the rain-slicked alley.',
            'shots': [
                {
                    'number': 1,
                    'start_ms': 0,
                    'composition': {'framing_id': 'comp-low-3-4', 'shot_size': 'Medium wide shot', 'framing': 'Low framing'},
                    'camera_chain': {
                        'movement_id': 'move-side-track',
                        'variant_id': 'side-track',
                        'position': 'Low near wet asphalt',
                        'movement': 'Side tracking',
                        'speed': 'normal',
                        'amplitude': 'normal',
                    },
                    'action_chain': {'primary_action': '<Subject 1> sprints across the alley'},
                },
            ],
        }
        layer_spec = {
            'version': 1,
            'advanced': False,
            'shots': [{'number': 1, 'action_chain': {'primary_action': 'Alternate angle'}}],
        }

        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(op='set_prompt_spec', box_id='b1', prompt_spec=spec),
                TimelineOperation(op='set_prompt_spec', box_id='b1', layer_id='l2', prompt_spec=layer_spec),
            ],
        )
        self.assertEqual(res1['applied_operations'], ['set_prompt_spec:b1', 'set_prompt_spec:b1/l2'])
        saved1 = json.loads(res1['document_json'])
        self.assertIn('structured-prompts-1', saved1['timeline']['requires'])
        self.assertEqual(saved1['timeline']['boxes'][0]['seed'], 18446744073709551615)
        self.assertEqual(saved1['timeline']['boxes'][0]['prompt_spec']['summary'], spec['summary'])
        self.assertEqual(saved1['timeline']['boxes'][0]['layers'][0]['prompt_spec']['version'], 1)

        # patch_prompt_spec deep-merges nested camera_chain without clobbering untouched sibling keys, and can add Shot 2.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [
                TimelineOperation(
                    op='patch_prompt_spec',
                    box_id='b1',
                    prompt_spec_patch={
                        'advanced': False,
                        'shots': [
                            {'number': 1, 'camera_chain': {'speed': 'fast', 'amplitude': 'large'}},
                            {'number': 2, 'start_ms': 2500, 'transition': 'cut', 'action_chain': {'primary_action': 'Turns back'}},
                        ],
                    },
                ),
            ],
        )
        self.assertEqual(res2['applied_operations'], ['patch_prompt_spec:b1'])
        saved2 = json.loads(res2['document_json'])
        patched_spec = saved2['timeline']['boxes'][0]['prompt_spec']
        self.assertIs(patched_spec['advanced'], False)
        self.assertEqual(patched_spec['shots'][0]['camera_chain']['position'], 'Low near wet asphalt')
        self.assertEqual(patched_spec['shots'][0]['camera_chain']['movement_id'], 'move-side-track')
        self.assertEqual(patched_spec['shots'][0]['camera_chain']['speed'], 'fast')
        self.assertEqual(patched_spec['shots'][0]['camera_chain']['amplitude'], 'large')
        self.assertEqual(patched_spec['shots'][0]['composition']['framing_id'], 'comp-low-3-4')
        self.assertEqual(len(patched_spec['shots']), 2)
        self.assertEqual(patched_spec['shots'][1]['start_ms'], 2500)
        self.assertEqual(patched_spec['shots'][1]['transition'], 'cut')

        # Detaching b1 keeps compiled prompt and keeps structured-prompts-1 while layer l2 still has prompt_spec.
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='detach_prompt_spec', box_id='b1')],
        )
        self.assertEqual(res3['applied_operations'], ['detach_prompt_spec:b1'])
        saved3 = json.loads(res3['document_json'])
        self.assertNotIn('prompt_spec', saved3['timeline']['boxes'][0])
        self.assertEqual(saved3['timeline']['boxes'][0]['prompt'], 'Opening')
        self.assertIn('structured-prompts-1', saved3['timeline']['requires'])

        # Detaching l2 removes the last prompt_spec and prunes structured-prompts-1 cleanly.
        res4 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='detach_prompt_spec', box_id='b1', layer_id='l2')],
        )
        self.assertEqual(res4['applied_operations'], ['detach_prompt_spec:b1/l2'])
        saved4 = json.loads(res4['document_json'])
        self.assertNotIn('prompt_spec', saved4['timeline']['boxes'][0]['layers'][0])
        self.assertEqual(saved4['timeline']['boxes'][0]['layers'][0]['prompt'], 'Alt compiled')
        self.assertNotIn('structured-prompts-1', saved4['timeline'].get('requires', []))

    def test_upsert_box_and_layer_reject_conflicting_raw_prompt_on_prompt_spec(self):
        box_spec = {
            'version': 1,
            'advanced': False,
            'shots': [{'number': 1, 'action_chain': {'primary_action': 'Walks forward'}}],
        }
        layer_spec = {
            'version': 1,
            'advanced': False,
            'shots': [{'number': 1, 'action_chain': {'primary_action': 'Close-up reaction'}}],
        }
        self.doc['timeline']['requires'] = ['structured-prompts-1', 'video-layers-1']
        self.doc['timeline']['boxes'][0]['prompt'] = 'Compiled box prompt.'
        self.doc['timeline']['boxes'][0]['prompt_spec'] = copy.deepcopy(box_spec)
        self.doc['timeline']['boxes'][0]['layers'] = [
            {'id': 'l2', 'seed': 9, 'prompt': 'Compiled layer prompt.', 'prompt_spec': copy.deepcopy(layer_spec)},
        ]

        # Differing raw prompt on box (with prompt_spec omitted OR unchanged) MUST fail with 400 / invalid_arguments.
        for bad_box_payload in (
            {'prompt': 'Hand-edited stale raw text'},
            {'prompt': 'Hand-edited stale raw text', 'prompt_spec': copy.deepcopy(box_spec)},
        ):
            with self.assertRaises(StudioError) as err:
                self.tools.h3_timeline_edit(
                    self.target,
                    copy.deepcopy(self.rev),
                    [TimelineOperation(op='upsert_box', box_id='b1', box=bad_box_payload)],
                )
            self.assertEqual(err.exception.code, 'invalid_arguments')
            self.assertEqual(err.exception.status, 400)

        # Differing raw prompt on layer (with prompt_spec omitted OR unchanged) MUST fail with 400 / invalid_arguments.
        for bad_layer_payload in (
            {'prompt': 'Hand-edited stale layer text'},
            {'prompt': 'Hand-edited stale layer text', 'prompt_spec': copy.deepcopy(layer_spec)},
        ):
            with self.assertRaises(StudioError) as err:
                self.tools.h3_timeline_edit(
                    self.target,
                    copy.deepcopy(self.rev),
                    [TimelineOperation(op='upsert_layer', box_id='b1', layer_id='l2', layer=bad_layer_payload)],
                )
            self.assertEqual(err.exception.code, 'invalid_arguments')
            self.assertEqual(err.exception.status, 400)

        # Exact-match compiled prompt passes idempotently for both box and layer!
        res_ok = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(op='upsert_box', box_id='b1', box={'prompt': 'Compiled box prompt.', 'frames': 73}),
                TimelineOperation(op='upsert_layer', box_id='b1', layer_id='l2', layer={'prompt': 'Compiled layer prompt.', 'seed': 10}),
            ],
        )
        saved_ok = json.loads(res_ok['document_json'])
        self.assertEqual(saved_ok['timeline']['boxes'][0]['frames'], 73)
        self.assertEqual(saved_ok['timeline']['boxes'][0]['layers'][0]['seed'], 10)

        # Updating prompt_spec OR explicitly detaching (prompt_spec=None) succeeds cleanly.
        updated_box_spec = copy.deepcopy(box_spec)
        updated_box_spec['summary'] = 'Updated summary.'
        res_detach = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(op='upsert_box', box_id='b1', box={'prompt_spec': updated_box_spec}),
                TimelineOperation(op='upsert_layer', box_id='b1', layer_id='l2', layer={'prompt_spec': None, 'prompt': 'Detached layer raw'}),
            ],
        )
        saved_detach = json.loads(res_detach['document_json'])
        self.assertEqual(saved_detach['timeline']['boxes'][0]['prompt_spec']['summary'], 'Updated summary.')
        self.assertNotIn('prompt_spec', saved_detach['timeline']['boxes'][0]['layers'][0])
        self.assertEqual(saved_detach['timeline']['boxes'][0]['layers'][0]['prompt'], 'Detached layer raw')

    def test_patch_prompt_spec_deep_merges_shot_camera_chain_and_rejects_raw_only_box(self):
        # Raw-only box rejects patch_prompt_spec with 400 / invalid_arguments.
        with self.assertRaises(StudioError) as raw_err:
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [TimelineOperation(op='patch_prompt_spec', box_id='b1', prompt_spec_patch={'summary': 'New'})],
            )
        self.assertEqual(raw_err.exception.code, 'invalid_arguments')
        self.assertEqual(raw_err.exception.status, 400)

        # Validation errors on set_prompt_spec / patch_prompt_spec / detach_prompt_spec.
        bad_ops = [
            TimelineOperation(op='set_prompt_spec', box_id='b1', prompt_spec={'version': 2, 'shots': [{'number': 1}]}),
            TimelineOperation(op='set_prompt_spec', box_id='b1', prompt_spec={'version': 1, 'shots': []}),
            TimelineOperation(op='set_prompt_spec', box_id='b1'),
            TimelineOperation(op='detach_prompt_spec'),
        ]
        for bad_op in bad_ops:
            with self.subTest(op=bad_op.op):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(self.target, copy.deepcopy(self.rev), [bad_op])
                self.assertEqual(err.exception.code, 'invalid_arguments')

        # Unknown patch keys or non-object nested patches fail cleanly on a structured box.
        self.doc['timeline']['boxes'][0]['prompt_spec'] = {
            'version': 1,
            'advanced': True,
            'shots': [{'number': 1, 'camera_chain': {'position': 'Low', 'movement': 'Orbit'}}],
        }
        for bad_patch in (
            {},
            {'bogus_top_key': True},
            {'shots': [{'number': 1, 'description': 'Forbidden redundant narrative'}]},
            {'shots': [{'number': 1, 'camera_chain': 'not-a-dict'}]},
            {'shots': [{'number': 0, 'style': 'Bad shot number'}]},
        ):
            with self.subTest(bad_patch=bad_patch):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(
                        self.target,
                        copy.deepcopy(self.rev),
                        [TimelineOperation(op='patch_prompt_spec', box_id='b1', prompt_spec_patch=bad_patch)],
                    )
                self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_detach_prompt_spec_shifts_shot_clocks_by_carry_ms_once_and_rejects_negative(self):
        self.doc['timeline']['requires'] = ['structured-prompts-1']
        self.doc['timeline']['boxes'].append({
            'id': 'b2',
            'frames': 121,
            'seed': 18446744073709551614,
            'cut': False,
            'prompt_spec': {
                'version': 1,
                'advanced': False,
                'shots': [
                    {'number': 1, 'action_chain': {'primary_action': 'Continues walking'}},
                    {'number': 2, 'start_ms': 2500, 'transition': 'cut', 'action_chain': {'primary_action': 'Turns around'}},
                    {'number': 10, 'start_ms': 59750, 'transition': 'continue', 'action_chain': {'primary_action': 'Exits frame'}},
                ],
            },
            'prompt': (
                'integrated_multimodal_description:\n'
                '[Shot 1] Continues walking. Mentions At 00:02.500, in prose.\n'
                '[Shot 2] At 00:02.500, the camera cuts to a new shot. Turns around.\n'
                '[Shot 10] At 00:59.750, the view continues without a cut. Exits frame.\n\n'
                'overall_soundscape:\nN/A\n\nnon_diegetic_music:\nN/A'
            ),
        })

        # Negative carry_ms fails cleanly with 400 / invalid_arguments.
        with self.assertRaises(StudioError) as bad_err:
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [TimelineOperation(op='detach_prompt_spec', box_id='b2', carry_ms=-1)],
            )
        self.assertEqual(bad_err.exception.code, 'invalid_arguments')
        self.assertEqual(bad_err.exception.status, 400)

        # Positive carry_ms shifts Shot 2+ timestamps into the continuing clip's generation clock.
        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='detach_prompt_spec', box_id='b2', carry_ms=500)],
        )
        self.assertEqual(res1['applied_operations'], ['detach_prompt_spec:b2'])
        saved1 = json.loads(res1['document_json'])
        b2 = saved1['timeline']['boxes'][1]
        self.assertNotIn('prompt_spec', b2)
        self.assertNotIn('structured-prompts-1', saved1['timeline'].get('requires', []))
        self.assertIn('[Shot 1] Continues walking. Mentions At 00:02.500, in prose.', b2['prompt'])
        self.assertIn('[Shot 2] At 00:03.000, the camera cuts to a new shot. Turns around.', b2['prompt'])
        self.assertIn('[Shot 10] At 01:00.250, the view continues without a cut. Exits frame.', b2['prompt'])

        # Calling detach_prompt_spec again on the already-raw box does not double-shift timestamps.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='detach_prompt_spec', box_id='b2', carry_ms=500)],
        )
        saved2 = json.loads(res2['document_json'])
        self.assertEqual(saved2['timeline']['boxes'][1]['prompt'], b2['prompt'])

    def test_upsert_bridge_accepts_compatible_two_axis_camera_and_preserves_fields(self):
        self.doc['timeline']['boxes'].append({
            'id': 'b2', 'frames': 90, 'seed': 18446744073709551614, 'cut': True, 'prompt': 'Second clip',
        })
        cam = {
            'movement_id': 'move-orbit-360',
            'variant_id': 'orbit-cw',
            'movement': 'Orbit',
            'direction': 'Full 360-degree clockwise rotation circling the subject',
            'speed': 'slow',
            'amplitude': 'large',
            'secondary_movement_id': 'move-crane',
            'secondary_variant_id': 'crane-up',
            'secondary_movement': 'Crane Up',
            'secondary_direction': 'Sweeping ascent lifting away from subject to reveal scale',
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(
                op='upsert_bridge',
                box_id='b2',
                bridge_mode='flf2va',
                bridge_frames=37,
                bridge_camera=cam,
            )],
        )
        self.assertEqual(res['applied_operations'], ['upsert_bridge:b2'])
        saved = json.loads(res['document_json'])
        self.assertIn('join-bridges-1', saved['timeline']['requires'])
        br = saved['timeline']['bridges'][0]
        self.assertEqual(br['camera'], cam)

        # Updating bridge_camera with empty secondary strings omits secondary keys cleanly.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(
                op='upsert_bridge',
                box_id='b2',
                bridge_camera={
                    'movement_id': 'move-orbit-360',
                    'variant_id': 'orbit-cw',
                    'movement': 'Orbit',
                    'secondary_movement_id': '  ',
                    'secondary_variant_id': '',
                    'secondary_movement': '',
                    'secondary_direction': '',
                },
            )],
        )
        saved2 = json.loads(res2['document_json'])
        br2 = saved2['timeline']['bridges'][0]
        for key in ('secondary_movement_id', 'secondary_variant_id', 'secondary_movement', 'secondary_direction'):
            self.assertNotIn(key, br2['camera'])

    def test_upsert_bridge_rejects_orphan_secondary_direction_and_axis_clash(self):
        self.doc['timeline']['boxes'].append({
            'id': 'b2', 'frames': 90, 'seed': 18446744073709551614, 'cut': True, 'prompt': 'Second clip',
        })
        cases = [
            (
                'orphan_secondary_direction',
                {'movement_id': 'move-orbit-360', 'movement': 'Orbit', 'secondary_direction': 'Lifting upward'},
                'requires camera.secondary_movement',
            ),
            (
                'secondary_variant_without_id',
                {'movement_id': 'move-orbit-360', 'movement': 'Orbit', 'secondary_variant_id': 'crane-up', 'secondary_movement': 'Crane Up'},
                'requires camera.secondary_movement_id',
            ),
            (
                'secondary_without_primary',
                {'secondary_movement_id': 'move-crane', 'secondary_movement': 'Crane Up'},
                'requires a non-empty movement or movement_id',
            ),
            (
                'static_plus_motion',
                {'movement_id': 'move-static', 'movement': 'Static Shot', 'secondary_movement_id': 'move-pan', 'secondary_movement': 'Pan Left'},
                'Static lock cannot combine with motion',
            ),
            (
                'orbit_plus_side_track',
                {'movement_id': 'move-orbit-360', 'movement': 'Orbit', 'secondary_movement_id': 'move-side-track', 'secondary_movement': 'Side Tracking'},
                'Both moves slide or orbit laterally',
            ),
            (
                'mount_rig_plus_drone',
                {'movement_id': 'move-mount-rig', 'movement': 'Mount Rig', 'secondary_movement_id': 'move-drone', 'secondary_movement': 'Drone Aerial'},
                'Attached rig cannot fly independently',
            ),
            (
                'name_only_clash_without_ids',
                {'movement': 'Orbit', 'secondary_movement': 'Side Tracking'},
                'Both moves slide or orbit laterally',
            ),
            (
                'same_movement_twice',
                {'movement_id': 'move-push-pull', 'secondary_movement_id': 'move-push-pull'},
                'Already selected as primary move',
            ),
        ]
        for label, bad_cam, expected_substr in cases:
            with self.subTest(case=label):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(
                        self.target,
                        copy.deepcopy(self.rev),
                        [TimelineOperation(op='upsert_bridge', box_id='b2', bridge_mode='flf2va', bridge_camera=bad_cam)],
                    )
                self.assertEqual(err.exception.code, 'invalid_arguments')
                self.assertIn(expected_substr, str(err.exception))

    def test_patch_and_set_prompt_spec_secondary_camera_roundtrip(self):
        spec = {
            'version': 1,
            'advanced': True,
            'shots': [{
                'number': 1,
                'action_chain': {'primary_action': '<Subject 1> strides into frame'},
                'camera_chain': {
                    'movement_id': 'move-orbit-360',
                    'variant_id': 'orbit-cw',
                    'movement': 'Orbit',
                    'direction': 'Full 360-degree clockwise rotation circling the subject',
                    'speed': 'slow',
                    'amplitude': 'large',
                    'secondary_movement_id': 'move-crane',
                    'secondary_variant_id': 'crane-up',
                    'secondary_movement': 'Crane Up',
                    'secondary_direction': 'Sweeping ascent lifting away from subject to reveal scale',
                },
            }],
        }
        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='set_prompt_spec', box_id='b1', prompt_spec=spec)],
        )
        saved1 = json.loads(res1['document_json'])
        cam1 = saved1['timeline']['boxes'][0]['prompt_spec']['shots'][0]['camera_chain']
        self.assertEqual(cam1['secondary_movement_id'], 'move-crane')
        self.assertEqual(cam1['secondary_variant_id'], 'crane-up')
        self.assertEqual(cam1['secondary_movement'], 'Crane Up')
        self.assertEqual(cam1['secondary_direction'], 'Sweeping ascent lifting away from subject to reveal scale')

        # Patch secondary camera fields to Roll Clockwise without clobbering primary fields.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(
                op='patch_prompt_spec',
                box_id='b1',
                prompt_spec_patch={
                    'shots': [{
                        'number': 1,
                        'camera_chain': {
                            'secondary_movement_id': 'move-roll',
                            'secondary_variant_id': 'roll-cw',
                            'secondary_movement': 'Roll Clockwise',
                            'secondary_direction': 'Slow clockwise horizon tilt',
                        },
                    }],
                },
            )],
        )
        saved2 = json.loads(res2['document_json'])
        cam2 = saved2['timeline']['boxes'][0]['prompt_spec']['shots'][0]['camera_chain']
        self.assertEqual(cam2['movement_id'], 'move-orbit-360')
        self.assertEqual(cam2['secondary_movement_id'], 'move-roll')
        self.assertEqual(cam2['secondary_movement'], 'Roll Clockwise')

        # Clear secondary camera fields back to "".
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(
                op='patch_prompt_spec',
                box_id='b1',
                prompt_spec_patch={
                    'shots': [{
                        'number': 1,
                        'camera_chain': {
                            'secondary_movement_id': '',
                            'secondary_variant_id': '',
                            'secondary_movement': '',
                            'secondary_direction': '',
                        },
                    }],
                },
            )],
        )
        saved3 = json.loads(res3['document_json'])
        cam3 = saved3['timeline']['boxes'][0]['prompt_spec']['shots'][0]['camera_chain']
        self.assertEqual(cam3['movement_id'], 'move-orbit-360')
        self.assertEqual(cam3['secondary_movement_id'], '')
        self.assertEqual(cam3['secondary_variant_id'], '')
        self.assertEqual(cam3['secondary_movement'], '')
        self.assertEqual(cam3['secondary_direction'], '')

    def test_mcp_movement_axes_matches_camera_catalog_and_rejects_clashes(self):
        repo_root = Path(__file__).resolve().parents[2]
        raw = (repo_root / 'web' / 'h3c_camera_catalog.mjs').read_text(encoding='utf-8').strip()
        prefix = 'export default '
        self.assertTrue(raw.startswith(prefix))
        body = raw[len(prefix):].rstrip()
        if body.endswith(';'):
            body = body[:-1].rstrip()
        catalog = json.loads(body)

        expected_axes = {m['id']: tuple(m['axes']) for m in catalog['movements']}
        self.assertEqual(len(expected_axes), 30)
        self.assertEqual(timeline_mod._MOVEMENT_AXES, expected_axes)

        # Every catalog camera_movement string resolves back to its movement id.
        for move in catalog['movements']:
            for variant in move['variants']:
                cname = variant['cues']['camera_movement'].strip().lower()
                self.assertEqual(timeline_mod._MOVEMENT_NAME_TO_ID.get(cname), move['id'], msg=f'Unmapped {cname!r}')

        # All 12 comboRecipes are verified compatible by the isolated MCP helper.
        recipes = catalog['comboRecipes']
        self.assertEqual(len(recipes), 12)
        for recipe in recipes:
            ok, reason = timeline_mod._can_combine_movements(
                recipe['primary']['movementId'],
                recipe['secondary']['movementId'],
            )
            self.assertTrue(ok, msg=f"Recipe {recipe['id']} failed: {reason}")
            self.assertEqual(reason, '')

        # Key physical clash rules return the exact plain-English reason strings.
        clashes = [
            ('move-orbit-360', 'move-orbit-360', 'Already selected as primary move'),
            ('move-static', 'move-pan', 'Static lock cannot combine with motion'),
            ('move-pov', 'move-mount-rig', 'Only one body-mounted rig allowed'),
            ('move-mount-rig', 'move-drone', 'Attached rig cannot fly independently'),
            ('move-push-pull', 'move-ground-skim', 'Both moves travel forward/back'),
            ('move-orbit-360', 'move-side-track', 'Both moves slide or orbit laterally'),
            ('move-crane', 'move-pedestal', 'Both moves change camera height'),
            ('move-pan', 'move-whip-pan', 'Both moves rotate horizontally'),
            ('move-tilt', 'move-vertical-arc', 'Both moves tilt up/down'),
            ('move-zoom', 'move-dolly-zoom', 'Both moves change optical zoom'),
            ('move-selfie', 'move-handheld', 'Already has handheld camera feel'),
        ]
        for a, b, expected_reason in clashes:
            ok, reason = timeline_mod._can_combine_movements(a, b)
            self.assertFalse(ok, msg=f'Expected clash for {a} + {b}')
            self.assertEqual(reason, expected_reason)

        # Adapter isolation: zero forbidden imports anywhere under mcp_adapter/src/.
        forbidden = {'h3_continuity', 'torch', 'av', 'folder_paths', 'comfy'}
        for py_path in sorted((repo_root / 'mcp_adapter' / 'src').rglob('*.py')):
            tree = ast.parse(py_path.read_text(encoding='utf-8'), filename=str(py_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split('.')[0], forbidden, msg=str(py_path))
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split('.')[0], forbidden, msg=str(py_path))

    def test_h3_timeline_edit_passes_through_prompt_warnings_from_save(self):
        expected_warnings = [{
            'box_id': 'b1',
            'code': 'non_camera_field_camera_leak',
            'severity': 'warning',
            'shot': 1,
            'path': 'shots[0].action_chain.primary_action',
            'message': "Shot 1 action_chain.primary_action mentions camera wording ('dolly in'); move camera framing/motion/lens/focus into composition or camera_chain.",
        }]
        base_save = self.host.routes[('POST', '/h3c/agent/projects/save')]

        def save_with_warnings(request):
            status, payload = base_save(request)
            if status == 200:
                payload = {**payload, 'prompt_warnings': expected_warnings}
            return status, payload

        self.host.routes[('POST', '/h3c/agent/projects/save')] = save_with_warnings
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(
                op='set_prompt_spec',
                box_id='b1',
                prompt_spec={
                    'version': 1,
                    'advanced': True,
                    'shots': [{'number': 1, 'action_chain': {'primary_action': 'Quick dolly in as she turns'}}],
                },
            )],
        )
        self.assertEqual(res['applied_operations'], ['set_prompt_spec:b1'])
        self.assertEqual(res.get('prompt_warnings'), expected_warnings)

        # Tool docstrings direct agents toward prompt_spec v1 camera isolation and lint checks.
        self.assertIn('prompt_warnings', self.tools.h3_timeline_edit.__doc__ or '')
        self.assertIn('camera_chain', self.tools.h3_timeline_edit.__doc__ or '')
        self.assertIn('non_camera_field_camera_leak', self.tools.h3_prompt_fields.__doc__ or '')
        self.assertIn('prompt_spec', self.tools.h3_story_run.__doc__ or '')

    def test_set_chain_settings_sparse_defaults_and_validation(self):
        ops = [
            TimelineOperation(
                op='set_chain_settings',
                chain_settings={
                    'context_noise': True,
                    'continuation_guide': 'auto',
                    'audio_feather': 6,
                    'audio_continuation': 'guide',
                    'vae_calibrator_strength': 0.5,
                    'video_slices': ['video2', 'video1'],
                },
            ),
        ]
        res = self.tools.h3_timeline_edit(self.target, {'project': 1, 'snapshot': 1}, ops)
        self.assertEqual(res['applied_operations'], ['set_chain_settings'])
        tl = self.doc['timeline']
        self.assertIs(tl['context_noise'], True)
        self.assertEqual(tl['continuation_guide'], 'auto')
        self.assertEqual(tl['audio_feather'], 6)
        self.assertEqual(tl['audio_continuation'], 'guide')
        self.assertEqual(tl['vae_calibrator_strength'], 0.5)
        self.assertEqual(tl['video_slices'], ['video1', 'video2'])

        # Resetting every key to its default pops all 6 keys (sparse JSON invariant)
        reset_ops = [
            TimelineOperation(
                op='set_chain_settings',
                chain_settings={
                    'context_noise': False,
                    'continuation_guide': True,
                    'audio_feather': 0,
                    'audio_continuation': 'freeze',
                    'vae_calibrator_strength': 0.0,
                    'video_slices': [],
                },
            ),
        ]
        self.tools.h3_timeline_edit(self.target, {'project': 2, 'snapshot': 1}, reset_ops)
        for key in ('context_noise', 'continuation_guide', 'audio_feather', 'audio_continuation', 'vae_calibrator_strength', 'video_slices'):
            self.assertNotIn(key, self.doc['timeline'])

        # Also verify setting vae_calibrator_strength=None clears an existing non-zero value sparsely
        self.tools.h3_timeline_edit(
            self.target, {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': 1})],
        )
        self.assertEqual(self.doc['timeline']['vae_calibrator_strength'], 1.0)
        self.tools.h3_timeline_edit(
            self.target, {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': None})],
        )
        self.assertNotIn('vae_calibrator_strength', self.doc['timeline'])

        bad_chain_ops = [
            TimelineOperation(op='set_chain_settings'),
            TimelineOperation(op='set_chain_settings', chain_settings={}),
            TimelineOperation(op='set_chain_settings', chain_settings={'unknown': True}),
            TimelineOperation(op='set_chain_settings', chain_settings={'context_noise': 'yes'}),
            TimelineOperation(op='set_chain_settings', chain_settings={'continuation_guide': 'always'}),
            TimelineOperation(op='set_chain_settings', chain_settings={'audio_feather': 17}),
            TimelineOperation(op='set_chain_settings', chain_settings={'audio_feather': True}),
            TimelineOperation(op='set_chain_settings', chain_settings={'audio_continuation': 'blend'}),
            TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': -0.1}),
            TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': 1.05}),
            TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': True}),
            TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': '0.5'}),
            TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': float('nan')}),
            TimelineOperation(op='set_chain_settings', chain_settings={'vae_calibrator_strength': float('inf')}),
            TimelineOperation(op='set_chain_settings', chain_settings={'video_slices': ['video0']}),
        ]
        for bad_op in bad_chain_ops:
            with self.subTest(bad_op=bad_op.model_dump(exclude_none=True)):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_timeline_edit(self.target, {'project': 5, 'snapshot': 1}, [bad_op])
                self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_upsert_and_remove_cut_transition_with_bridge_conflict_and_requires(self):
        # Add a second box with cut=True
        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(op='upsert_box', box_id='b2', box={'frames': 48, 'cut': True, 'prompt': 'Second'}),
                TimelineOperation(
                    op='upsert_cut_transition',
                    box_id='b2',
                    transition_type='wipe',
                    transition_frames=24,
                    wipe_direction='right',
                    audio_offset=-12,
                    audio_crossfade=6,
                ),
            ],
        )
        self.assertEqual(res1['applied_operations'], ['upsert_box:b2', 'upsert_cut_transition:b2'])
        tl = self.doc['timeline']
        self.assertIn('cut-transitions-1', tl['requires'])
        self.assertEqual(len(tl['cut_transitions']), 1)
        ct = tl['cut_transitions'][0]
        self.assertEqual(ct['before'], 'b2')
        self.assertEqual(ct['type'], 'wipe')
        self.assertEqual(ct['frames'], 24)
        self.assertEqual(ct['direction'], 'right')
        self.assertEqual(ct['audio_offset'], -12)
        self.assertEqual(ct['audio_crossfade'], 6)
        # Box fields remain untouched (no layout_key change)
        self.assertNotIn('cut_transitions', tl['boxes'][1])

        # Attempting to add an active AI bridge on the same cut is rejected
        with self.assertRaises(StudioError) as err:
            self.tools.h3_timeline_edit(
                self.target,
                {'project': 2, 'snapshot': 1},
                [
                    TimelineOperation(
                        op='upsert_bridge',
                        box_id='b2',
                        bridge_mode='edit',
                        left_frames=10,
                        right_frames=10,
                        bridge_prompt='Smooth pan',
                    )
                ],
            )
        self.assertEqual(err.exception.code, 'invalid_arguments')
        self.assertIn('cut transition', str(err.exception).lower())

        # Bypassed AI bridge on the same cut succeeds
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [
                TimelineOperation(
                    op='upsert_bridge',
                    box_id='b2',
                    bridge_mode='edit',
                    left_frames=10,
                    right_frames=10,
                    bridge_prompt='Smooth pan',
                    bypass=True,
                )
            ],
        )
        self.assertEqual(res2['revision']['project'], 3)

        # Un-bypassing the bridge while visual transition is still active fails
        with self.assertRaises(StudioError) as err2:
            self.tools.h3_timeline_edit(
                self.target,
                {'project': 3, 'snapshot': 1},
                [TimelineOperation(op='upsert_bridge', box_id='b2', bypass=False)],
            )
        self.assertEqual(err2.exception.code, 'invalid_arguments')

        # Switching cut transition to audio-only (type='none') then un-bypassing bridge succeeds
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [
                TimelineOperation(
                    op='upsert_cut_transition',
                    box_id='b2',
                    transition_type='none',
                    transition_frames=0,
                    audio_offset=8,
                    audio_crossfade=4,
                ),
                TimelineOperation(op='upsert_bridge', box_id='b2', bypass=False),
            ],
        )
        self.assertEqual(res3['revision']['project'], 4)
        self.assertEqual(self.doc['timeline']['cut_transitions'][0]['type'], 'none')
        self.assertEqual(self.doc['timeline']['cut_transitions'][0]['audio_offset'], 8)

        # Removing cut transition prunes cut-transitions-1 from requires
        res4 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='remove_cut_transition', box_id='b2')],
        )
        self.assertEqual(res4['revision']['project'], 5)
        self.assertNotIn('cut_transitions', self.doc['timeline'])
        self.assertNotIn('cut-transitions-1', self.doc['timeline'].get('requires', []))

    def test_patch_per_channel_non_overlap_parity(self):
        # Active ai_chunk (keep_original) + overlapping active audio_patch are allowed together
        ops = [
            TimelineOperation(
                op='add_patch',
                box_id='b1',
                patch={'id': 'p_vis', 'kind': 'ai_chunk', 'in_frame': 10, 'out_frame': 40, 'audio_mode': 'keep_original'},
            ),
            TimelineOperation(
                op='add_patch',
                box_id='b1',
                patch={'id': 'p_aud', 'kind': 'audio_patch', 'in_frame': 10, 'out_frame': 40, 'audio_mode': 'mute'},
            ),
        ]
        res = self.tools.h3_timeline_edit(self.target, {'project': 1, 'snapshot': 1}, ops)
        self.assertEqual(res['revision']['project'], 2)

        # Overlapping active visual patch is rejected on video channel
        with self.assertRaises(StudioError) as err_v:
            self.tools.h3_timeline_edit(
                self.target,
                {'project': 2, 'snapshot': 1},
                [TimelineOperation(op='add_patch', box_id='b1', patch={'id': 'p_vis2', 'kind': 'keyframe_chunk', 'in_frame': 20, 'out_frame': 50})],
            )
        self.assertEqual(err_v.exception.code, 'invalid_arguments')
        self.assertIn('video channel', str(err_v.exception))

        # Switching visual patch audio_mode to regenerate while overlapping active audio_patch is rejected on audio channel
        with self.assertRaises(StudioError) as err_a:
            self.tools.h3_timeline_edit(
                self.target,
                {'project': 2, 'snapshot': 1},
                [TimelineOperation(op='update_patch', box_id='b1', patch_id='p_vis', patch={'audio_mode': 'regenerate'})],
            )
        self.assertEqual(err_a.exception.code, 'invalid_arguments')
        self.assertIn('audio channel', str(err_a.exception))

        # Bypassing the overlapping audio_patch in the same atomic edit allows switching p_vis to regenerate
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [
                TimelineOperation(op='update_patch', box_id='b1', patch_id='p_vis', patch={'audio_mode': 'regenerate'}),
                TimelineOperation(op='update_patch', box_id='b1', patch_id='p_aud', patch={'bypass': True}),
            ],
        )
        self.assertEqual(res2['revision']['project'], 3)

    def test_retime_box_and_split_box_reconcile_overlap_switches_and_upsert_box_syncs_requires(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'clip-edits-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'A', 'speed': 0.5},
                {'id': 'b2', 'track': 'v2', 'start': 40, 'frames': 48, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'B'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b1', 'to': 'b2', 'at': 60, 'fade': 8, 'sound': 'screen'},
            ],
        }
        # Speeding b1 up from 0.5x (96f) to 1.0x (48f) shrinks overlap [40, 96) -> [40, 48); sw1 must clamp!
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='retime_box', box_id='b1', speed=1.0)],
        )
        saved = json.loads(res['document_json'])
        sw = saved['timeline']['overlap_switches'][0]
        self.assertGreater(sw['at'], 40)
        self.assertLess(sw['at'], 48)
        self.assertGreaterEqual(sw['at'] - sw['fade'] // 2, 40)
        self.assertLessEqual(sw['at'] + (sw['fade'] + 1) // 2, 48)

        # Speeding b1 up to 2.0x (24f) eliminates overlap with b2 [40, 88); sw1 must be pruned!
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='retime_box', box_id='b1', speed=2.0)],
        )
        saved2 = json.loads(res2['document_json'])
        self.assertEqual(saved2['timeline']['overlap_switches'], [])

        # Resetting retiming via upsert_box strips clip-edits-1 from requires when no edits remain
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box={'id': 'b1', 'speed': 1.0})],
        )
        saved3 = json.loads(res3['document_json'])
        self.assertNotIn('clip-edits-1', saved3['timeline'].get('requires', []))

    def test_timeline_edit_ripples_and_clamps_markers_across_clip_ops(self):
        self.doc['timeline'] = {
            'version': 1,
            'boxes': [
                {'id': 'b1', 'frames': 39, 'seed': 1, 'prompt': 'Shot 1'},
                {'id': 'b2', 'frames': 34, 'seed': 2, 'prompt': 'Shot 2'},
                {'id': 'b3', 'frames': 34, 'seed': 3, 'prompt': 'Shot 3'},
            ],
            'markers': [
                {'id': 'm1', 'frame': 10, 'label': 'Clip 1'},
                {'id': 'm2', 'frame': 50, 'label': 'Clip 2'},
                {'id': 'm3', 'frame': 85, 'label': 'Clip 3'},
            ],
        }
        # 1. Trim b1 [5, 30) -> visible 25f: m1 -> 5, m2 -> 36 (25 + 11), m3 -> 71 (59 + 12)
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='trim_box', box_id='b1', trim_in=5, trim_out=30)],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertEqual([(m['id'], m['frame']) for m in saved['markers']], [('m1', 5), ('m2', 36), ('m3', 71)])

        # 2. Split b2 at local frame 15 -> m2 (local 11 < 15) stays at 36, m3 stays at 71
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b2', new_box_id='b2_right', frame=15)],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        self.assertEqual([(m['id'], m['frame']) for m in saved2['markers']], [('m1', 5), ('m2', 36), ('m3', 71)])

        # 3. Delete b2_right (19f) -> m3 shifts left by 19 (71 -> 52)
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b2_right')],
        )
        saved3 = json.loads(res3['document_json'])['timeline']
        self.assertEqual([(m['id'], m['frame']) for m in saved3['markers']], [('m1', 5), ('m2', 36), ('m3', 52)])

        # 4. ripple_markers=False keeps absolute frames while clamping past shortened sequence end
        # Current total: 25 + 15 + 34 = 74; deleting b2 (15f) shrinks total to 59 (max frame 58)
        self.doc['timeline']['markers'].append({'id': 'm_end', 'frame': 70, 'label': 'Near end'})
        res4 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b2')],
            ripple_markers=False,
        )
        saved4 = json.loads(res4['document_json'])['timeline']
        self.assertEqual(
            [(m['id'], m['frame']) for m in saved4['markers']],
            [('m1', 5), ('m2', 36), ('m3', 52), ('m_end', 58)],
        )

    def test_timeline_edit_multitrack_cutaway_delete_preserves_underlying_marker(self):
        self.doc['timeline'] = {
            'version': 1,
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
                {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
            ],
            'boxes': [
                {'id': 'v1_base', 'track': 'v1', 'start': 0, 'frames': 100, 'exact': True, 'seed': 1, 'prompt': 'Base'},
                {'id': 'v2_cut', 'track': 'v2', 'start': 30, 'frames': 30, 'exact': True, 'seed': 2, 'prompt': 'Cutaway'},
                {'id': 'v2_gap', 'track': 'v2', 'start': 110, 'frames': 30, 'exact': True, 'seed': 3, 'prompt': 'Over gap'},
            ],
            'markers': [
                {'id': 'm_cut', 'frame': 45, 'label': 'On cutaway above v1'},
                {'id': 'm_gap', 'frame': 120, 'label': 'Over gap'},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(op='delete_box', box_id='v2_cut'),
                TimelineOperation(op='delete_box', box_id='v2_gap'),
            ],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertEqual([(m['id'], m['frame']) for m in saved['markers']], [('m_cut', 45)])

    def test_timeline_edit_ripple_false_defers_bounds_clamping_across_batch(self):
        self.doc['timeline'] = {
            'version': 1,
            'boxes': [
                {'id': 'b1', 'frames': 40, 'exact': True, 'seed': 1, 'prompt': 'Shot 1'},
                {'id': 'b2', 'frames': 60, 'exact': True, 'seed': 2, 'prompt': 'Shot 2'},
            ],
            'markers': [
                {'id': 'm_early', 'frame': 10, 'label': 'Early'},
                {'id': 'm_late', 'frame': 85, 'label': 'Late'},
                {'id': 'm_oob', 'frame': 120, 'label': 'Past final end'},
            ],
        }
        # Delete b2 (temporarily shortening timeline to 40f), then insert replacement b3 (70f -> final 110f).
        # With ripple_markers=False, m_late (85) must NOT be prematurely clamped to 39 after delete_box;
        # only m_oob (120) should clamp to final max frame 109.
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(op='delete_box', box_id='b2'),
                TimelineOperation(
                    op='upsert_box',
                    box_id='b3',
                    box={'frames': 70, 'exact': True, 'seed': 3, 'prompt': 'Replacement'},
                ),
            ],
            ripple_markers=False,
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertEqual(
            [(m['id'], m['frame']) for m in saved['markers']],
            [('m_early', 10), ('m_late', 85), ('m_oob', 109)],
        )

    def test_retime_box_and_reversed_split_box_reconcile_markers(self):
        self.doc['timeline'] = {
            'version': 1,
            'boxes': [
                {'id': 'b1', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Shot 1'},
                {'id': 'b2', 'frames': 48, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'Shot 2'},
            ],
            'markers': [
                {'id': 'm1', 'frame': 24, 'label': 'Mid b1'},
                {'id': 'm2', 'frame': 60, 'label': 'In b2'},
            ],
        }
        # 1. Speeding b1 to 2.0x (48 -> 24f): m1 -> 12, m2 -> 36
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='retime_box', box_id='b1', speed=2.0)],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertEqual([(m['id'], m['frame']) for m in saved['markers']], [('m1', 12), ('m2', 36)])

        # 2. Resetting speed + reversing b1 (24 -> 48f): m1 -> 23 (source frame 24 reversed), m2 -> 60
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='retime_box', box_id='b1', speed=1.0, reverse=True)],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        self.assertEqual([(m['id'], m['frame']) for m in saved2['markers']], [('m1', 23), ('m2', 60)])

        # 3. Splitting reversed b1 at clip-local offset 12 (source 36) keeps m1 at 23 and m2 at 60
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_r', frame=12)],
        )
        saved3 = json.loads(res3['document_json'])['timeline']
        self.assertEqual([(m['id'], m['frame']) for m in saved3['markers']], [('m1', 23), ('m2', 60)])

        # 4. ripple_markers=False clamps past shortened sequence end after retime_box
        self.doc['timeline']['markers'].append({'id': 'm_end', 'frame': 90, 'label': 'Near end'})
        res4 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 4, 'snapshot': 1},
            [TimelineOperation(op='retime_box', box_id='b2', speed=2.0)],
            ripple_markers=False,
        )
        saved4 = json.loads(res4['document_json'])['timeline']
        # Total shrinks from 96 (12 + 36 + 48) to 72 (12 + 36 + 24), so max frame is 71
        self.assertEqual(
            [(m['id'], m['frame']) for m in saved4['markers']],
            [('m1', 23), ('m2', 60), ('m_end', 71)],
        )

    def test_delete_box_reconciles_overlap_switches_bridges_transitions_and_requires(self):
        self.doc['timeline'] = {
            'version': 1,
            'opaque_meta': {'keep': 'yes'},
            'requires': ['timeline-tracks-1', 'join-bridges-1', 'cut-transitions-1', 'clip-edits-1', 'structured-prompts-1', 'clip-loras-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 18446744073709551615, 'prompt': 'A'},
                {
                    'id': 'b2', 'track': 'v1', 'start': 48, 'frames': 48, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'B',
                    'trim_in': 2,
                    'prompt_spec': {'version': 1, 'shots': [{'number': 1, 'action_chain': {'subject_action': 'walks'}}]},
                    'lora_overrides': [{'name': 'style.safetensors', 'strength_model': 0.8, 'enabled': True}],
                },
                {'id': 'b3', 'track': 'v2', 'start': 40, 'frames': 48, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b2', 'to': 'b3', 'at': 60, 'fade': 4, 'sound': 'screen'},
            ],
            'bridges': [
                {'before': 'b2', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'bypass': True, 'prompt': ''},
            ],
            'cut_transitions': [
                {'before': 'b2', 'type': 'cross_dissolve', 'frames': 12, 'audio_offset': 0, 'audio_crossfade': 0},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='delete_box', box_id='b2')],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertEqual(saved['opaque_meta'], {'keep': 'yes'})
        self.assertEqual(saved['boxes'][0]['seed'], 18446744073709551615)
        self.assertEqual(saved['overlap_switches'], [])
        self.assertEqual(saved['bridges'], [])
        self.assertNotIn('cut_transitions', saved)
        reqs = saved.get('requires', [])
        self.assertIn('timeline-tracks-1', reqs)
        for cleared in ('join-bridges-1', 'cut-transitions-1', 'clip-edits-1', 'structured-prompts-1', 'clip-loras-1'):
            self.assertNotIn(cleared, reqs)
        self.assertEqual(
            res['reconciliation'],
            {
                'overlap_switches': {'dropped': ['sw1']},
                'bridges': {'dropped': ['b2']},
                'cut_transitions': {'dropped': ['b2']},
            },
        )

    def test_trim_box_resolves_overlaps_reconciles_switches_ripples_markers_and_prunes_joins(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'clip-edits-1', 'cut-transitions-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 60, 'exact': True, 'trim_out': 30, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'track': 'v1', 'start': 30, 'frames': 40, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'B'},
                {'id': 'b3', 'track': 'v2', 'start': 20, 'frames': 50, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b1', 'to': 'b3', 'at': 25, 'fade': 4, 'sound': 'screen'},
                {'id': 'sw2', 'from': 'b2', 'to': 'b3', 'at': 45, 'fade': 8, 'sound': 'screen'},
            ],
            'cut_transitions': [
                {'before': 'b2', 'type': 'cross_dissolve', 'frames': 12, 'audio_offset': 0, 'audio_crossfade': 0},
            ],
            'markers': [
                {'id': 'm_b2', 'frame': 35, 'label': 'On b2'},
            ],
        }
        # 1. Lengthen b1 from 30f to 60f (clear_trim_out=True): b2 shifts 30 -> 60, sw2 clamps into [60, 70),
        #    marker on b2 ripples to post-reconcile placement 65, and b2 remains adjacent so cut_transition survives.
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='trim_box', box_id='b1', clear_trim_out=True)],
        )
        saved = json.loads(res['document_json'])['timeline']
        boxes = {b['id']: b for b in saved['boxes']}
        self.assertEqual(boxes['b2']['start'], 60)
        sw_by_id = {s['id']: s for s in saved['overlap_switches']}
        self.assertEqual(sw_by_id['sw1']['at'], 25)
        self.assertGreaterEqual(sw_by_id['sw2']['at'] - sw_by_id['sw2']['fade'] // 2, 60)
        self.assertLessEqual(sw_by_id['sw2']['at'] + (sw_by_id['sw2']['fade'] + 1) // 2, 70)
        self.assertEqual([(m['id'], m['frame']) for m in saved['markers']], [('m_b2', 65)])
        self.assertEqual(len(saved['cut_transitions']), 1)
        self.assertEqual(res['reconciliation'], {'overlap_switches': {'clamped': ['sw2']}})

        # 2. Shorten b1 to 18f: opens gap before b2 (start=60) and ends overlap with b3 (start=20).
        #    sw1 and cut_transition before b2 must both be dropped.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='trim_box', box_id='b1', trim_out=18)],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        self.assertEqual([s['id'] for s in saved2['overlap_switches']], ['sw2'])
        self.assertNotIn('cut_transitions', saved2)
        self.assertNotIn('cut-transitions-1', saved2.get('requires', []))
        self.assertEqual(
            res2['reconciliation'],
            {
                'overlap_switches': {'dropped': ['sw1']},
                'cut_transitions': {'dropped': ['b2']},
            },
        )

    def test_freeze_frame_resolves_overlaps_reconciles_switches_and_prunes_bridges(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'join-bridges-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'track': 'v1', 'start': 48, 'frames': 48, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'B'},
                {'id': 'b3', 'track': 'v2', 'start': 40, 'frames': 48, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b1', 'to': 'b3', 'at': 44, 'fade': 4, 'sound': 'screen'},
            ],
            'bridges': [
                {'before': 'b2', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'prompt': ''},
            ],
        }
        # 1. Lengthen b1 via freeze_frame (48 -> 72): b2 shifts 48 -> 72, sw1 stays valid, no reconciliation summary.
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='freeze_frame', box_id='b1', freeze={'source_take': 't1', 'source_frame': 0, 'frames': 72})],
        )
        saved = json.loads(res['document_json'])['timeline']
        boxes = {b['id']: b for b in saved['boxes']}
        self.assertEqual(boxes['b2']['start'], 72)
        self.assertEqual(len(saved['overlap_switches']), 1)
        self.assertEqual(len(saved['bridges']), 1)
        self.assertNotIn('reconciliation', res)

        # 2. Shorten b1 via freeze_frame (72 -> 24): drops sw1 (no overlap with b3@40) and drops bridge before b2@72.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='freeze_frame', box_id='b1', freeze={'source_take': 't1', 'source_frame': 0, 'frames': 24})],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        self.assertEqual(saved2['overlap_switches'], [])
        self.assertEqual(saved2['bridges'], [])
        self.assertNotIn('join-bridges-1', saved2.get('requires', []))
        self.assertIn('clip-edits-1', saved2.get('requires', []))
        self.assertEqual(
            res2['reconciliation'],
            {
                'overlap_switches': {'dropped': ['sw1']},
                'bridges': {'dropped': ['b2']},
            },
        )

    def test_upsert_box_reconciles_overlaps_switches_bridges_transitions_and_requires(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'join-bridges-1', 'cut-transitions-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'track': 'v1', 'start': 48, 'frames': 48, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'B'},
                {'id': 'b3', 'track': 'v1', 'start': 96, 'frames': 48, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'C'},
                {'id': 'b4', 'track': 'v2', 'start': 40, 'frames': 48, 'exact': True, 'cut': True, 'seed': 4, 'prompt': 'D'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b2', 'to': 'b4', 'at': 60, 'fade': 4, 'sound': 'screen'},
            ],
            'bridges': [
                {'before': 'b2', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'prompt': ''},
            ],
            'cut_transitions': [
                {'before': 'b3', 'type': 'cross_dissolve', 'frames': 12, 'audio_offset': 0, 'audio_crossfade': 0},
            ],
        }
        # 1. Clear cut on b2 -> bridge before b2 becomes non-fresh and must be dropped.
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_box', box_id='b2', box={'cut': False})],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertEqual(saved['bridges'], [])
        self.assertNotIn('join-bridges-1', saved.get('requires', []))
        self.assertEqual(res['reconciliation'], {'bridges': {'dropped': ['b2']}})

        # 2. Move b2 to track v2 at start=40 -> overlaps b4 on v2 (pushes b4 to 88), drops sw1 (now same track),
        #    and drops cut_transition before b3 (no longer has adjacent predecessor on v1).
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b2', box={'track': 'v2', 'start': 40, 'cut': True})],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        boxes2 = {b['id']: b for b in saved2['boxes']}
        # b2 is earlier in boxes than b4, so b2 stays at 40..88 and b4 shifts to 88..136
        self.assertEqual(boxes2['b2']['start'], 40)
        self.assertEqual(boxes2['b4']['start'], 88)
        self.assertEqual(saved2['overlap_switches'], [])
        self.assertNotIn('cut_transitions', saved2)
        self.assertNotIn('cut-transitions-1', saved2.get('requires', []))
        self.assertEqual(
            res2['reconciliation'],
            {
                'overlap_switches': {'dropped': ['sw1']},
                'cut_transitions': {'dropped': ['b3']},
            },
        )

        # 3. Insert a new clip b5 overlapping b1 on v1 -> resolves overlap on v1 cleanly.
        res3 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 3, 'snapshot': 1},
            [TimelineOperation(op='upsert_box', box_id='b5', box={'track': 'v1', 'start': 20, 'frames': 30, 'exact': True, 'cut': True, 'seed': 5, 'prompt': 'E'})],
        )
        saved3 = json.loads(res3['document_json'])['timeline']
        boxes3 = {b['id']: b for b in saved3['boxes']}
        self.assertEqual(boxes3['b1']['start'], 0)
        self.assertEqual(boxes3['b5']['start'], 48)
        self.assertEqual(boxes3['b3']['start'], 96)
        self.assertNotIn('reconciliation', res3)

    def test_multi_op_batch_reconciles_each_step_and_works_on_managed_project(self):
        managed_target = Target(kind='managed', id='mp1')
        managed_state = {
            'id': 'mp1',
            'name': 'Managed Multi-Track',
            'revision': 1,
            'settings': {'width': 768, 'height': 448},
            'timeline': {
                'version': 1,
                'opaque_tag': 'preserve-me',
                'requires': ['timeline-tracks-1', 'join-bridges-1', 'cut-transitions-1', 'clip-edits-1'],
                'tracks': [
                    {'id': 'v1', 'type': 'video', 'name': 'V1'},
                    {'id': 'v2', 'type': 'video', 'name': 'V2'},
                ],
                'boxes': [
                    {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 18446744073709551614, 'prompt': 'A'},
                    {'id': 'b2', 'track': 'v1', 'start': 48, 'frames': 48, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'B'},
                    {'id': 'b3', 'track': 'v2', 'start': 30, 'frames': 40, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'C'},
                ],
                'overlap_switches': [
                    {'id': 'sw1', 'from': 'b1', 'to': 'b3', 'at': 40, 'fade': 4, 'sound': 'screen'},
                    {'id': 'sw2', 'from': 'b2', 'to': 'b3', 'at': 58, 'fade': 4, 'sound': 'screen'},
                ],
                'bridges': [
                    {'before': 'b2', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'prompt': ''},
                ],
                'markers': [
                    {'id': 'm1', 'frame': 54, 'label': 'In b2'},
                ],
            },
        }
        self.host.routes[('GET', '/h3c/api/v1/projects/mp1')] = lambda r: (200, copy.deepcopy(managed_state))

        def put_managed(request):
            body = json.loads(request['body'])
            self.assertEqual(body['expected_revision'], managed_state['revision'])
            managed_state['timeline'] = body['timeline']
            managed_state['revision'] += 1
            return 200, copy.deepcopy(managed_state)

        self.host.routes[('PUT', '/h3c/api/v1/projects/mp1')] = put_managed

        # Batch:
        # 1. retime_box b1 to 0.5x (48 -> 96f): shifts b2 48 -> 96, drops sw2 (b2@96 no longer overlaps b3@30..70),
        #    ripples m1 from 54 (b2+6) -> 102!
        # 2. split_box b2 at 20 -> b2 (96..116) + b2_r (116..144), m1 stays at 102.
        # 3. upsert_box b1 to frames=24 (speed 0.5x -> 48f, ends at 48 < b2@96): opens gap before b2 -> drops bridge!
        #    Also clamps sw1 (overlap [30, 48) still fits at=40, fade=4).
        # 4. trim_box b1 trim_out=10 (speed 0.5x -> 20f, ends at 20 < b3@30): drops sw1!
        res = self.tools.h3_timeline_edit(
            managed_target,
            {'project': 1},
            [
                TimelineOperation(op='retime_box', box_id='b1', speed=0.5),
                TimelineOperation(op='split_box', box_id='b2', new_box_id='b2_r', frame=20),
                TimelineOperation(op='upsert_box', box_id='b1', box={'frames': 24}),
                TimelineOperation(op='trim_box', box_id='b1', trim_out=10),
            ],
        )
        tl = managed_state['timeline']
        self.assertEqual(tl['opaque_tag'], 'preserve-me')
        boxes = {b['id']: b for b in tl['boxes']}
        self.assertEqual(boxes['b1']['seed'], 18446744073709551614)
        self.assertEqual(boxes['b2']['start'], 96)
        self.assertEqual(boxes['b2_r']['start'], 116)
        self.assertEqual(tl['overlap_switches'], [])
        self.assertEqual(tl['bridges'], [])
        self.assertNotIn('join-bridges-1', tl.get('requires', []))
        self.assertEqual([(m['id'], m['frame']) for m in tl['markers']], [('m1', 102)])
        self.assertEqual(
            res['reconciliation'],
            {
                'overlap_switches': {'dropped': ['sw2', 'sw1']},
                'bridges': {'dropped': ['b2']},
            },
        )

    def test_mcp_adapter_has_zero_h3_continuity_imports(self):
        src_root = Path(timeline_mod.__file__).resolve().parents[1]
        for py_file in sorted(src_root.rglob('*.py')):
            tree = ast.parse(py_file.read_text(encoding='utf-8'), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(
                            alias.name == 'h3_continuity' or alias.name.startswith('h3_continuity.'),
                            f'Forbidden host import {alias.name!r} in {py_file}',
                        )
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ''
                    self.assertFalse(
                        mod == 'h3_continuity' or mod.startswith('h3_continuity.'),
                        f'Forbidden host import from {mod!r} in {py_file}',
                    )

    def test_reconcile_visible_frames_non_exact_snap_up_preserves_bridges_transitions_and_switches(self):
        # Fresh b1 with frames=48 (non-exact) snaps up on 17k+5 grid to 56f.
        # b2 starts at 56 (adjacent to snapped b1) with a cut_transition, and b3 on v2 overlaps [48, 56).
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'cut-transitions-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'track': 'v1', 'start': 56, 'frames': 48, 'cut': True, 'seed': 2, 'prompt': 'B'},
                {'id': 'b3', 'track': 'v2', 'start': 48, 'frames': 22, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b1', 'to': 'b3', 'at': 52, 'fade': 4, 'sound': 'screen'},
            ],
            'cut_transitions': [
                {'before': 'b2', 'type': 'cross_dissolve', 'frames': 8, 'audio_offset': 0, 'audio_crossfade': 0},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_box', box_id='b1', box={'prompt': 'A updated'})],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertNotIn('reconciliation', res)
        self.assertEqual(len(saved['cut_transitions']), 1)
        self.assertEqual(saved['overlap_switches'], [{'id': 'sw1', 'from': 'b1', 'to': 'b3', 'at': 52, 'fade': 4, 'sound': 'screen'}])
        self.assertEqual(saved['boxes'][1]['start'], 56)

    def test_reconcile_visible_frames_non_exact_snap_down_and_continuing_preserves_adjacency(self):
        # Fresh b1 with frames=44 (non-exact) snaps down on 17k+5 grid to 39f.
        # Continuing b2 at start=39 with frames=48 (non-exact, cut=False) snaps on 17k grid to 51f -> ends at 90.
        # Cut b3 at start=90 has a bridge before b3.
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'join-bridges-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 44, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'track': 'v1', 'start': 39, 'frames': 48, 'cut': False, 'seed': 2, 'prompt': 'B'},
                {'id': 'b3', 'track': 'v1', 'start': 90, 'frames': 39, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'bridges': [
                {'before': 'b3', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'prompt': ''},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_box', box_id='b1', box={'prompt': 'A updated'})],
        )
        saved = json.loads(res['document_json'])['timeline']
        boxes = {b['id']: b for b in saved['boxes']}
        self.assertNotIn('reconciliation', res)
        self.assertEqual(boxes['b2']['start'], 39)
        self.assertEqual(boxes['b3']['start'], 90)
        self.assertEqual(len(saved['bridges']), 1)

    def test_reconcile_visible_frames_seconds_and_float_frames(self):
        # Fresh b1 defined via seconds=2.5 (no frames, non-exact): round(2.5*24)=60 -> snaps to 56f.
        # b2 defined via exact float frames=48.4 -> round(48.4)=48f, starts at 56, ends at 104.
        # b3 on v2 overlaps b1 at [48, 56); b4 on v1 starts at 104 with bridge before b4.
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'join-bridges-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'seconds': 2.5, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'track': 'v1', 'start': 56, 'frames': 48.4, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'B'},
                {'id': 'b4', 'track': 'v1', 'start': 104, 'frames': 39, 'cut': True, 'seed': 4, 'prompt': 'D'},
                {'id': 'b3', 'track': 'v2', 'start': 48, 'frames': 22, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b1', 'to': 'b3', 'at': 52, 'fade': 4, 'sound': 'screen'},
            ],
            'bridges': [
                {'before': 'b2', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'prompt': ''},
                {'before': 'b4', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'prompt': ''},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_box', box_id='b1', box={'prompt': 'A updated'})],
        )
        saved = json.loads(res['document_json'])['timeline']
        boxes = {b['id']: b for b in saved['boxes']}
        self.assertNotIn('reconciliation', res)
        self.assertEqual(boxes['b2']['start'], 56)
        self.assertEqual(boxes['b4']['start'], 104)
        self.assertEqual(len(saved['bridges']), 2)
        self.assertEqual(saved['overlap_switches'][0]['at'], 52)

    def test_reconcile_visible_frames_freeze_omitted_frames_defaults_to_24(self):
        # Freeze clip b1 omits freeze.frames (host defaults to 24) while box.frames is 73.
        # b2 starts at 24 (adjacent to 24f freeze, NOT 73f), and b3 on v2 overlaps [16, 24).
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'clip-edits-1', 'join-bridges-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {
                    'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 73, 'seed': 1, 'prompt': 'A',
                    'freeze': {'source_take': 'take_1', 'source_frame': 0},
                },
                {'id': 'b2', 'track': 'v1', 'start': 24, 'frames': 39, 'cut': True, 'seed': 2, 'prompt': 'B'},
                {'id': 'b3', 'track': 'v2', 'start': 16, 'frames': 24, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b1', 'to': 'b3', 'at': 20, 'fade': 4, 'sound': 'screen'},
            ],
            'bridges': [
                {'before': 'b2', 'mode': 'flf2va', 'frames': 37, 'seam_mode': 'auto', 'prompt': ''},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_box', box_id='b1', box={'prompt': 'A updated'})],
        )
        saved = json.loads(res['document_json'])['timeline']
        boxes = {b['id']: b for b in saved['boxes']}
        self.assertNotIn('reconciliation', res)
        self.assertEqual(boxes['b2']['start'], 24)
        self.assertEqual(len(saved['bridges']), 1)
        self.assertEqual(saved['overlap_switches'][0]['at'], 20)

    def test_extend_clip_multitrack_reconciles_switches_and_preserves_clip_edits_requires(self):
        # Multi-track timeline: b1 (0..39) -> b2 (39..78) on v1; b3 (50..89) on v2.
        # sw1 switches b2 -> b3 at frame 60 (overlap [50, 78)).
        # Grid-snapped tail extend of b1 by +34f ripples b2 to 73..112 -> overlap with b3 shrinks to [73, 89),
        # so sw1 must be clamped into [73, 89) (at >= 75 for fade=4) and reported in reconciliation.
        # A following prompt-only upsert_box must NOT strip 'clip-edits-1' because b1 has generative_extend!
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 39, 'cut': True, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'track': 'v1', 'start': 39, 'frames': 39, 'cut': True, 'seed': 2, 'prompt': 'B'},
                {'id': 'b3', 'track': 'v2', 'start': 50, 'frames': 39, 'cut': True, 'seed': 3, 'prompt': 'C'},
            ],
            'overlap_switches': [
                {'id': 'sw1', 'from': 'b2', 'to': 'b3', 'at': 60, 'fade': 4, 'sound': 'screen'},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(op='extend_clip', box_id='b1', direction='tail', delta_frames=34, snap_mode='grid', ripple=True),
                TimelineOperation(op='upsert_box', box_id='b2', box={'prompt': 'B updated'}),
            ],
        )
        saved = json.loads(res['document_json'])['timeline']
        boxes = {b['id']: b for b in saved['boxes']}
        self.assertEqual(boxes['b1']['frames'], 73)
        self.assertIn('generative_extend', boxes['b1'])
        self.assertEqual(boxes['b2']['start'], 73)
        self.assertEqual(saved['overlap_switches'][0]['at'], 75)
        self.assertEqual(res['reconciliation'], {'overlap_switches': {'clamped': ['sw1']}})
        self.assertIn('clip-edits-1', saved.get('requires', []))

    def test_delete_box_removing_only_marker_strips_stale_clip_edits_requires(self):
        # Deleting b2 drops the timeline's only marker via _reconcile_markers;
        # no other clip edits remain, so stale 'clip-edits-1' must be stripped from requires.
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['clip-edits-1'],
            'boxes': [
                {'id': 'b1', 'frames': 39, 'seed': 1, 'prompt': 'A'},
                {'id': 'b2', 'frames': 39, 'cut': True, 'seed': 2, 'prompt': 'B'},
            ],
            'markers': [
                {'id': 'm1', 'frame': 50, 'label': 'Only marker on b2'},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='delete_box', box_id='b2')],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertNotIn('markers', saved)
        self.assertNotIn('clip-edits-1', saved.get('requires', []))

    def test_split_box_with_stacked_layers_sets_cut_and_strips_layers_from_right(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['video-layers-1'],
            'boxes': [
                {
                    'id': 'b1',
                    'frames': 90,
                    'seed': 18446744073709551615,
                    'first': 'ref1',
                    'generative_extend': {'mode': 'tail', 'frames': 17, 'prompt': 'Extend'},
                    'prompt': 'Main angle',
                    'layers': [
                        {'id': 'b1_l2', 'seed': 101, 'prompt': 'Alt angle 2'},
                        {'id': 'b1_l3', 'seed': 102, 'prompt': 'Alt angle 3'},
                    ],
                    'switch': {'fade': 0, 'cuts': [{'at': 30, 'to': 'b1_l2'}, {'at': 60, 'to': 'b1_l3'}]},
                },
                {
                    'id': 'b_frz',
                    'frames': 48,
                    'cut': True,
                    'freeze': {'source_take': '2026-11-08T10:00:00', 'source_frame': 5, 'frames': 48},
                    'prompt': 'Freeze hold',
                },
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_r', frame=40),
                TimelineOperation(op='split_box', box_id='b_frz', new_box_id='b_frz_r', frame=20),
            ],
        )
        saved = json.loads(res['document_json'])['timeline']
        by_id = {b['id']: b for b in saved['boxes']}

        left = by_id['b1']
        right = by_id['b1_r']
        self.assertEqual([l['id'] for l in left['layers']], ['b1_l2', 'b1_l3'])
        self.assertIn('switch', left)
        self.assertEqual(left['first'], 'ref1')
        self.assertIn('generative_extend', left)
        self.assertIs(right['cut'], True)
        self.assertNotIn('layers', right)
        self.assertNotIn('switch', right)
        self.assertNotIn('first', right)
        self.assertNotIn('generative_extend', right)
        self.assertEqual(right['seed'], 18446744073709551615)

        # Freeze split also sets cut=True and exact=True on right clip
        self.assertIs(by_id['b_frz_r']['cut'], True)
        self.assertIs(by_id['b_frz_r']['exact'], True)

        # All box and layer IDs across the timeline remain globally unique
        all_ids = [b['id'] for b in saved['boxes']] + [
            l['id'] for b in saved['boxes'] for l in (b.get('layers') or [])
        ]
        self.assertEqual(len(all_ids), len(set(all_ids)))

    def test_split_box_partitions_and_rebases_patches_on_normal_and_reversed_clips(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['clip-edits-1'],
            'boxes': [
                {
                    'id': 'b1',
                    'frames': 90,
                    'exact': True,
                    'seed': 11,
                    'prompt': 'Normal clip',
                    'patches': [
                        {
                            'id': 'p_before',
                            'kind': 'ai_chunk',
                            'in_frame': 0,
                            'out_frame': 20,
                            'active_take': 'stale_before',
                        },
                        {
                            'id': 'p_kf',
                            'kind': 'keyframe_chunk',
                            'in_frame': 15,
                            'out_frame': 70,
                            'fade_in': 4,
                            'fade_out': 6,
                            'active_take': 'stale_kf',
                            'guide_frame': 20,
                            'keyframe_image': {'filename': 'g1.png', 'type': 'input'},
                            'keyframe_guides': [
                                {'frame': 20, 'image': {'filename': 'g1.png', 'type': 'input'}},
                            ],
                            'spatial_mask': {
                                'file': {'filename': 'm0.png', 'subfolder': '', 'type': 'output'},
                                'keyframes': [
                                    {'frame': 15, 'tx': 0, 'ty': 0, 'sx': 1, 'sy': 1, 'rot_deg': 0},
                                    {'frame': 69, 'tx': 108, 'ty': 54, 'sx': 2, 'sy': 2, 'rot_deg': 108},
                                ],
                            },
                            'visual_boxes': [
                                {
                                    'id': 1,
                                    'intent': 'change',
                                    'note': 'hand',
                                    'keyframes': [
                                        {'frame': 15, 'bbox': [0.1, 0.1, 0.2, 0.2], 'visible': True},
                                        {'frame': 69, 'bbox': [0.64, 0.64, 0.2, 0.2], 'visible': True},
                                    ],
                                },
                                {
                                    'id': 2,
                                    'intent': 'change',
                                    'note': 'left-only',
                                    'keyframes': [
                                        {'frame': 20, 'bbox': [0.2, 0.2, 0.1, 0.1], 'visible': True},
                                        {'frame': 35, 'bbox': None, 'visible': False},
                                    ],
                                },
                            ],
                            'lock_to_boxes': True,
                        },
                        {
                            'id': 'p_after',
                            'kind': 'ai_chunk',
                            'in_frame': 75,
                            'out_frame': 88,
                            'active_take': 'stale_after',
                        },
                    ],
                },
                {
                    'id': 'b_lock_drop',
                    'frames': 60,
                    'exact': True,
                    'cut': True,
                    'seed': 12,
                    'prompt': 'Lock drop test',
                    'patches': [
                        {
                            'id': 'p_lock',
                            'kind': 'ai_chunk',
                            'in_frame': 10,
                            'out_frame': 50,
                            'visual_boxes': [
                                {
                                    'id': 1,
                                    'intent': 'change',
                                    'note': 'early only',
                                    'keyframes': [
                                        {'frame': 10, 'bbox': [0.1, 0.1, 0.2, 0.2], 'visible': True},
                                        {'frame': 25, 'bbox': None, 'visible': False},
                                    ],
                                },
                            ],
                            'lock_to_boxes': True,
                        },
                    ],
                },
                {
                    'id': 'b_rev',
                    'frames': 80,
                    'exact': True,
                    'cut': True,
                    'reverse': True,
                    'seed': 13,
                    'prompt': 'Reversed clip',
                    'patches': [
                        {'id': 'pr_low', 'kind': 'ai_chunk', 'in_frame': 5, 'out_frame': 25, 'active_take': 't_low'},
                        {
                            'id': 'pr_mid',
                            'kind': 'ai_chunk',
                            'in_frame': 30,
                            'out_frame': 70,
                            'fade_in': 3,
                            'fade_out': 5,
                            'active_take': 't_mid',
                        },
                        {'id': 'pr_high', 'kind': 'ai_chunk', 'in_frame': 72, 'out_frame': 78, 'active_take': 't_high'},
                    ],
                },
            ],
        }

        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_r', frame=40),
                TimelineOperation(op='split_box', box_id='b_lock_drop', new_box_id='b_lock_drop_r', frame=30),
                TimelineOperation(op='split_box', box_id='b_rev', new_box_id='b_rev_r', frame=30),
            ],
        )
        saved = json.loads(res['document_json'])['timeline']
        by_id = {b['id']: b for b in saved['boxes']}

        # 1. Normal clip split at frame 40
        b1_left, b1_right = by_id['b1'], by_id['b1_r']
        self.assertIs(b1_right['cut'], True)
        self.assertEqual([p['id'] for p in b1_left['patches']], ['p_before', 'p_kf'])
        self.assertEqual(len(b1_right['patches']), 2)
        right_kf_split, right_after = b1_right['patches']
        self.assertEqual(right_after['id'], 'p_after')
        self.assertNotEqual(right_kf_split['id'], 'p_kf')
        self.assertTrue(right_kf_split['id'].startswith('p_'))

        left_kf = b1_left['patches'][1]
        self.assertEqual((left_kf['in_frame'], left_kf['out_frame']), (15, 40))
        self.assertEqual((left_kf['fade_in'], left_kf['fade_out']), (4, 0))
        self.assertEqual(left_kf['kind'], 'keyframe_chunk')
        self.assertEqual(left_kf['guide_frame'], 20)
        self.assertEqual([g['frame'] for g in left_kf['keyframe_guides']], [20])
        self.assertEqual([kf['frame'] for kf in left_kf['spatial_mask']['keyframes']], [15, 39])
        self.assertAlmostEqual(left_kf['spatial_mask']['keyframes'][1]['tx'], 108 * (39 - 15) / (69 - 15), places=5)
        self.assertEqual([vb['id'] for vb in left_kf['visual_boxes']], [1, 2])
        self.assertEqual([kf['frame'] for kf in left_kf['visual_boxes'][0]['keyframes']], [15, 39])
        self.assertIs(left_kf['lock_to_boxes'], True)

        self.assertEqual((right_kf_split['in_frame'], right_kf_split['out_frame']), (40, 70))
        self.assertEqual((right_kf_split['fade_in'], right_kf_split['fade_out']), (0, 6))
        # Guide at frame 20 was on left half -> right half downgrades to ai_chunk
        self.assertEqual(right_kf_split['kind'], 'ai_chunk')
        self.assertNotIn('guide_frame', right_kf_split)
        self.assertEqual(right_kf_split['keyframe_guides'], [])
        self.assertEqual([kf['frame'] for kf in right_kf_split['spatial_mask']['keyframes']], [40, 69])
        self.assertAlmostEqual(right_kf_split['spatial_mask']['keyframes'][0]['tx'], 108 * (40 - 15) / (69 - 15), places=5)
        # Box 2 was hidden before frame 40 -> dropped from right half; box 1 survives with interpolated frame 40
        self.assertEqual([vb['id'] for vb in right_kf_split['visual_boxes']], [1])
        self.assertEqual([kf['frame'] for kf in right_kf_split['visual_boxes'][0]['keyframes']], [40, 69])
        self.assertIs(right_kf_split['lock_to_boxes'], True)

        # 2. lock_to_boxes clears on right half when no 'change' visual box survives
        lock_right_patch = by_id['b_lock_drop_r']['patches'][0]
        self.assertIsNone(lock_right_patch['visual_boxes'])
        self.assertIs(lock_right_patch['lock_to_boxes'], False)

        # 3. Reversed clip split at visible offset 30 -> source split_at = 50
        # Left plays [50, 80) -> gets right half of straddling patch [50, 70) (fresh id, fade_in=0) + pr_high
        # Right plays [0, 50) -> gets pr_low + left half of straddling patch [30, 50) (original id, fade_out=0)
        rev_left, rev_right = by_id['b_rev'], by_id['b_rev_r']
        self.assertIs(rev_right['cut'], True)
        self.assertEqual(len(rev_left['patches']), 2)
        rev_left_split, rev_left_high = rev_left['patches']
        self.assertNotEqual(rev_left_split['id'], 'pr_mid')
        self.assertEqual((rev_left_split['in_frame'], rev_left_split['out_frame']), (50, 70))
        self.assertEqual((rev_left_split['fade_in'], rev_left_split['fade_out']), (0, 5))
        self.assertEqual(rev_left_high['id'], 'pr_high')

        self.assertEqual([p['id'] for p in rev_right['patches']], ['pr_low', 'pr_mid'])
        rev_right_split = rev_right['patches'][1]
        self.assertEqual((rev_right_split['in_frame'], rev_right_split['out_frame']), (30, 50))
        self.assertEqual((rev_right_split['fade_in'], rev_right_split['fade_out']), (3, 0))

        # No patch anywhere carries active_take, and all patch IDs are globally unique
        all_patch_ids = []
        for box in saved['boxes']:
            for p in box.get('patches') or []:
                self.assertNotIn('active_take', p)
                all_patch_ids.append(p['id'])
        self.assertEqual(len(all_patch_ids), len(set(all_patch_ids)))

    def test_split_box_splits_audio_box_windows_across_left_and_right(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['box-audio-windows-1'],
            'boxes': [
                {'id': 'b1', 'frames': 96, 'exact': True, 'seed': 1, 'prompt': 'Scene'},
            ],
            'audio_clips': [
                {
                    'id': 'ac_span',
                    'slot': 'audio1',
                    'start': 0.0,
                    'source_start': 10.0,
                    'duration': 4.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio1'},
                        'placement': {'start': 0.0, 'source_start': 10.0, 'duration': 4.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 10.0, 'duration': 4.0}},
                    },
                },
                {
                    'id': 'ac_before',
                    'slot': 'audio2',
                    'start': 0.0,
                    'source_start': 5.0,
                    'duration': 1.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio2'},
                        'placement': {'start': 0.0, 'source_start': 5.0, 'duration': 1.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 5.0, 'duration': 1.0}},
                    },
                },
                {
                    'id': 'ac_after',
                    'slot': 'audio3',
                    'start': 2.0,
                    'source_start': 20.0,
                    'duration': 2.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio3'},
                        'placement': {'start': 2.0, 'source_start': 20.0, 'duration': 2.0},
                        'by_box': {'b1': {'offset': 2.0, 'source_start': 20.0, 'duration': 2.0}},
                    },
                },
            ],
        }
        # Split at frame 36 (1.5s at 24fps)
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_r', frame=36)],
        )
        saved = json.loads(res['document_json'])['timeline']
        clips = {c['id']: c['box_windows']['by_box'] for c in saved['audio_clips']}

        self.assertEqual(clips['ac_span']['b1'], {'offset': 0.0, 'source_start': 10.0, 'duration': 1.5})
        self.assertEqual(clips['ac_span']['b1_r'], {'offset': 1.5, 'source_start': 11.5, 'duration': 2.5})

        self.assertEqual(clips['ac_before'], {'b1': {'offset': 0.0, 'source_start': 5.0, 'duration': 1.0}})
        self.assertEqual(clips['ac_after'], {'b1_r': {'offset': 2.0, 'source_start': 20.0, 'duration': 2.0}})

    def test_split_box_retargets_overlap_switches_in_tracks_mode(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 100, 'exact': True, 'seed': 1, 'prompt': 'Main'},
                {'id': 'b2', 'track': 'v2', 'start': 10, 'frames': 30, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'Cut L'},
                {'id': 'b3', 'track': 'v2', 'start': 60, 'frames': 35, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'Cut R'},
            ],
            'overlap_switches': [
                {'id': 'sw_left', 'from': 'b1', 'to': 'b2', 'at': 25, 'fade': 4, 'sound': 'b1'},
                {'id': 'sw_right', 'from': 'b1', 'to': 'b3', 'at': 75, 'fade': 6, 'sound': 'b1'},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_r', frame=50)],
        )
        saved = json.loads(res['document_json'])['timeline']
        by_id = {b['id']: b for b in saved['boxes']}
        self.assertIs(by_id['b1_r']['cut'], True)
        self.assertEqual(by_id['b1_r']['start'], 50)

        switches = {sw['id']: sw for sw in saved['overlap_switches']}
        self.assertEqual(set(switches), {'sw_left', 'sw_right'})
        self.assertEqual(switches['sw_left'], {'id': 'sw_left', 'from': 'b1', 'to': 'b2', 'at': 25, 'fade': 4, 'sound': 'b1'})
        self.assertEqual(switches['sw_right'], {'id': 'sw_right', 'from': 'b1_r', 'to': 'b3', 'at': 75, 'fade': 6, 'sound': 'b1_r'})

    def test_split_box_continuing_non_exact_clip_pins_frames_and_exact(self):
        # 1. Continuing 17k clip (frames=68) in tracks mode followed immediately by b3 at start=141 (73 + 68)
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [{'id': 'v1', 'type': 'video', 'name': 'V1'}],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 73, 'seed': 1, 'prompt': 'Fresh opener'},
                {'id': 'b2', 'track': 'v1', 'start': 73, 'frames': 68, 'seed': 2, 'prompt': 'Continuing 17k'},
                {'id': 'b3', 'track': 'v1', 'start': 141, 'frames': 39, 'cut': True, 'seed': 3, 'prompt': 'Next clip'},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b2', new_box_id='b2_r', frame=30)],
        )
        saved = json.loads(res['document_json'])['timeline']
        by_id = {b['id']: b for b in saved['boxes']}
        right = by_id['b2_r']
        self.assertIs(right['cut'], True)
        self.assertEqual(right['frames'], 68)
        self.assertIs(right['exact'], True)
        self.assertEqual(right['trim_in'], 30)
        self.assertNotIn('trim_out', right)
        self.assertEqual(right['start'], 103)
        # Next clip must not be pushed or overlapped (103 + (68 - 30) == 141)
        self.assertEqual(by_id['b3']['start'], 141)

        # 2. Continuing non-exact clip (frames=60 -> snapped to 68) split at 60
        self.doc['timeline'] = {
            'version': 1,
            'boxes': [
                {'id': 'b1', 'frames': 73, 'seed': 1, 'prompt': 'Fresh opener'},
                {'id': 'b2', 'frames': 60, 'seed': 2, 'prompt': 'Continuing snapped to 68'},
            ],
        }
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b2', new_box_id='b2_r', frame=60)],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        by_id2 = {b['id']: b for b in saved2['boxes']}
        right2 = by_id2['b2_r']
        self.assertIs(right2['cut'], True)
        self.assertEqual(right2['frames'], 68)
        self.assertIs(right2['exact'], True)
        self.assertEqual(right2['trim_in'], 60)
        self.assertNotIn('trim_out', right2)

    def test_split_box_rejects_new_box_id_colliding_with_timeline_ids(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1', 'video-layers-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {
                    'id': 'b1',
                    'track': 'v1',
                    'start': 0,
                    'frames': 90,
                    'exact': True,
                    'seed': 1,
                    'prompt': 'Main',
                    'layers': [{'id': 'b1_l2', 'seed': 2, 'prompt': 'Layer'}],
                },
                {'id': 'b2', 'track': 'v2', 'start': 10, 'frames': 40, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'Cut'},
            ],
            'overlap_switches': [
                {'id': 'sw_1', 'from': 'b1', 'to': 'b2', 'at': 25, 'fade': 0, 'sound': 'screen'},
            ],
        }
        for colliding_id in ('b1_l2', 'v1', 'sw_1'):
            with self.assertRaises(StudioError) as ctx:
                self.tools.h3_timeline_edit(
                    self.target,
                    {'project': 1, 'snapshot': 1},
                    [TimelineOperation(op='split_box', box_id='b1', new_box_id=colliding_id, frame=40)],
                )
            self.assertEqual(ctx.exception.code, 'invalid_arguments')

    def test_split_box_seconds_defined_clip_retargets_overlap_switches(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                # seconds=4.0 -> 96 frames -> snapped fresh (17k+5) to 90 frames
                {'id': 'b1', 'track': 'v1', 'start': 0, 'seconds': 4.0, 'seed': 1, 'prompt': 'Main sec'},
                {'id': 'b2', 'track': 'v2', 'start': 55, 'seconds': 1.5, 'cut': True, 'seed': 2, 'prompt': 'Cut R'},
            ],
            'overlap_switches': [
                {'id': 'sw_r', 'from': 'b1', 'to': 'b2', 'at': 70, 'fade': 4, 'sound': 'b1'},
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='split_box', box_id='b1', new_box_id='b1_r', frame=45)],
        )
        saved = json.loads(res['document_json'])['timeline']
        by_id = {b['id']: b for b in saved['boxes']}
        right = by_id['b1_r']
        self.assertEqual(right['frames'], 90)
        self.assertNotIn('seconds', right)
        self.assertEqual(right['start'], 45)
        switches = {sw['id']: sw for sw in saved['overlap_switches']}
        self.assertEqual(switches['sw_r'], {'id': 'sw_r', 'from': 'b1_r', 'to': 'b2', 'at': 70, 'fade': 4, 'sound': 'b1_r'})

    def test_upsert_audio_clip_trims_rebase_keyframes_and_clamp_fades_while_keeping_explicit_validation(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['audio-mix-1'],
            'boxes': [{'id': 'b1', 'frames': 144, 'exact': True, 'seed': 1, 'prompt': 'Scene'}],
            'audio_clips': [
                {
                    'slot': 'audio4',
                    'file': {'type': 'input', 'filename': 'music.wav'},
                    'start': 0.0,
                    'source_start': 0.0,
                    'duration': 6.0,
                    'in_full_video': True,
                    'fade_in_sec': 2.0,
                    'fade_out_sec': 2.0,
                    'volume_keyframes': [
                        {'t_sec': 1.0, 'gain_db': -6.0},
                        {'t_sec': 4.0, 'gain_db': -24.0},
                        {'t_sec': 5.5, 'gain_db': -12.0},
                    ],
                },
            ],
        }
        # 1) Shortening duration without explicit fades or volume_keyframes clamps fades and prunes out-of-range keyframes
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_audio_clip', audio_slot='audio4', audio_clip={'duration': 3.0})],
        )
        saved = json.loads(res['document_json'])['timeline']
        clip = saved['audio_clips'][0]
        self.assertEqual(clip['duration'], 3.0)
        self.assertAlmostEqual(clip['fade_in_sec'], 1.5, places=4)
        self.assertAlmostEqual(clip['fade_out_sec'], 1.5, places=4)
        self.assertEqual(clip['volume_keyframes'], [{'t_sec': 1.0, 'gain_db': -6.0}])

        # 2) Advancing source_start shifts remaining keyframes by old_source_start - new_source_start
        self.doc['timeline'] = saved
        res2 = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_audio_clip', audio_slot='audio4', audio_clip={'source_start': 0.5})],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        clip2 = saved2['audio_clips'][0]
        self.assertEqual(clip2['source_start'], 0.5)
        self.assertEqual(clip2['volume_keyframes'], [{'t_sec': 0.5, 'gain_db': -6.0}])

        # 3) Advancing source_start past all keyframes deletes volume_keyframes
        self.doc['timeline'] = saved2
        res3 = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='upsert_audio_clip', audio_slot='audio4', audio_clip={'source_start': 2.0})],
        )
        saved3 = json.loads(res3['document_json'])['timeline']
        clip3 = saved3['audio_clips'][0]
        self.assertNotIn('volume_keyframes', clip3)

        # 4) Explicitly passing out-of-range volume_keyframes still raises StudioError
        self.doc['timeline'] = saved3
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [
                    TimelineOperation(
                        op='upsert_audio_clip',
                        audio_slot='audio4',
                        audio_clip={'duration': 3.0, 'volume_keyframes': [{'t_sec': 4.5, 'gain_db': -12.0}]},
                    )
                ],
            )
        self.assertEqual(ctx.exception.code, 'invalid_arguments')

        # 5) Explicitly passing fades exceeding duration still raises StudioError
        with self.assertRaises(StudioError) as ctx_fade:
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [
                    TimelineOperation(
                        op='upsert_audio_clip',
                        audio_slot='audio4',
                        audio_clip={'fade_in_sec': 2.5, 'fade_out_sec': 2.0},
                    )
                ],
            )
        self.assertEqual(ctx_fade.exception.code, 'invalid_arguments')

    def test_delete_box_prunes_locked_audio_windows_and_preserves_other_bindings(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['box-audio-windows-1'],
            'boxes': [
                {'id': 'b1', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'One'},
                {'id': 'b2', 'frames': 48, 'exact': True, 'seed': 2, 'prompt': 'Two'},
                {'id': 'b3', 'frames': 48, 'exact': True, 'seed': 3, 'prompt': 'Three'},
            ],
            'audio_clips': [
                {
                    'id': 'ac1',
                    'slot': 'audio1',
                    'start': 0.0,
                    'source_start': 0.0,
                    'duration': 6.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio1'},
                        'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 6.0},
                        'by_box': {
                            'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 2.0},
                            'b2': {'offset': 0.0, 'source_start': 2.0, 'duration': 2.0},
                            'b3': {'offset': 0.0, 'source_start': 4.0, 'duration': 2.0},
                        },
                    },
                },
                {
                    'id': 'ac2',
                    'slot': 'audio2',
                    'start': 2.0,
                    'source_start': 1.0,
                    'duration': 2.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio2'},
                        'placement': {'start': 2.0, 'source_start': 1.0, 'duration': 2.0},
                        'by_box': {
                            'b2': {'offset': 0.0, 'source_start': 1.0, 'duration': 2.0},
                        },
                    },
                },
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b2')],
        )
        saved = json.loads(res['document_json'])['timeline']
        clips = {c['id']: c for c in saved['audio_clips']}
        self.assertEqual(
            clips['ac1']['box_windows']['by_box'],
            {
                'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 2.0},
                'b3': {'offset': 0.0, 'source_start': 4.0, 'duration': 2.0},
            },
        )
        self.assertEqual(clips['ac2']['box_windows']['by_box'], {})
        self.assertIn('box-audio-windows-1', saved.get('requires', []))
        self.assertEqual(res['reconciliation'], {'audio_windows': {'pruned_boxes': ['b2']}})

    def test_delete_box_single_track_reconciles_cast_memory_pins_and_looks(self):
        self.doc['timeline'] = {
            'version': 1,
            'boxes': [
                {'id': 'b1', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'One'},
                {'id': 'b2', 'frames': 48, 'exact': True, 'seed': 2, 'prompt': 'Two'},
                {'id': 'b3', 'frames': 48, 'exact': True, 'seed': 3, 'prompt': 'Three'},
            ],
            'bible': {
                'next': 3,
                'entities': [
                    {
                        'id': 'e1',
                        'name': 'Ada',
                        'kind': 'character',
                        'pins': [{'box': 'b1', 'frame': 0}, {'box': 'b2', 'frame': 12}],
                        'looks': [
                            {'from': 'b1', 'description': 'red coat'},
                            {'from': 'b3', 'description': 'blue scarf'},
                        ],
                    },
                    {
                        'id': 'e2',
                        'name': 'Ben',
                        'kind': 'character',
                        'pins': [{'box': 'b1', 'frame': 4}],
                        'looks': [
                            {'from': 'b1', 'description': 'hat'},
                            {'from': 'b2', 'description': 'no hat'},
                        ],
                    },
                ],
            },
        }
        # Delete b1: e1 look rebases b1 -> b2 (unoccupied), e2 look drops (b2 already has look), pins on b1 removed.
        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b1')],
        )
        saved1 = json.loads(res1['document_json'])['timeline']
        entities1 = {e['id']: e for e in saved1['bible']['entities']}
        self.assertEqual(entities1['e1']['pins'], [{'box': 'b2', 'frame': 12}])
        self.assertEqual(
            entities1['e1']['looks'],
            [{'from': 'b2', 'description': 'red coat'}, {'from': 'b3', 'description': 'blue scarf'}],
        )
        self.assertEqual(entities1['e2']['pins'], [])
        self.assertEqual(entities1['e2']['looks'], [{'from': 'b2', 'description': 'no hat'}])
        self.assertEqual(
            res1['reconciliation'],
            {
                'cast_memory': {
                    'pins_removed': [
                        {'entity': 'e1', 'box': 'b1'},
                        {'entity': 'e2', 'box': 'b1'},
                    ],
                    'looks_rebased': [{'entity': 'e1', 'from': 'b1', 'to': 'b2'}],
                    'looks_dropped': [{'entity': 'e2', 'from': 'b1'}],
                },
            },
        )

        # Delete b3 (last clip): e1 look from b3 has no next clip and is dropped.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b3')],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        entities2 = {e['id']: e for e in saved2['bible']['entities']}
        self.assertEqual(entities2['e1']['looks'], [{'from': 'b2', 'description': 'red coat'}])
        self.assertEqual(
            res2['reconciliation'],
            {'cast_memory': {'looks_dropped': [{'entity': 'e1', 'from': 'b3'}]}},
        )

    def test_delete_box_multitrack_rebases_cast_memory_looks_on_same_track(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'V1'},
                {'id': 'v2', 'type': 'video', 'name': 'V2'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'V1 first'},
                {'id': 'b2', 'track': 'v2', 'start': 24, 'frames': 48, 'exact': True, 'cut': True, 'seed': 2, 'prompt': 'V2 cutaway'},
                {'id': 'b3', 'track': 'v1', 'start': 96, 'frames': 48, 'exact': True, 'cut': True, 'seed': 3, 'prompt': 'V1 second'},
            ],
            'bible': {
                'next': 3,
                'entities': [
                    {
                        'id': 'e1',
                        'name': 'Ada',
                        'kind': 'character',
                        'pins': [{'box': 'b1', 'frame': 0}],
                        'looks': [{'from': 'b1', 'description': 'jacket'}],
                    },
                    {
                        'id': 'e2',
                        'name': 'Ben',
                        'kind': 'character',
                        'looks': [{'from': 'b2', 'description': 'glasses'}],
                    },
                ],
            },
        }
        # Deleting b1 on v1 rebases e1's look to b3 (next on v1, across a gap), NOT b2 on v2.
        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b1')],
        )
        saved1 = json.loads(res1['document_json'])['timeline']
        entities1 = {e['id']: e for e in saved1['bible']['entities']}
        self.assertEqual(entities1['e1']['pins'], [])
        self.assertEqual(entities1['e1']['looks'], [{'from': 'b3', 'description': 'jacket'}])
        self.assertEqual(
            res1['reconciliation'],
            {
                'cast_memory': {
                    'pins_removed': [{'entity': 'e1', 'box': 'b1'}],
                    'looks_rebased': [{'entity': 'e1', 'from': 'b1', 'to': 'b3'}],
                },
            },
        )

        # Deleting b2 (only clip on v2) drops e2's look even though b3 starts later on v1.
        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='delete_box', box_id='b2')],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        entities2 = {e['id']: e for e in saved2['bible']['entities']}
        self.assertEqual(entities2['e2']['looks'], [])
        self.assertEqual(
            res2['reconciliation'],
            {'cast_memory': {'looks_dropped': [{'entity': 'e2', 'from': 'b2'}]}},
        )

    def test_upsert_audio_clip_auto_unlocks_on_source_or_placement_change_and_syncs_requires(self):
        base_file = {'filename': 'score_a.wav', 'subfolder': '', 'type': 'input'}
        next_file = {'filename': 'score_b.wav', 'subfolder': '', 'type': 'input'}
        cases = [
            ('start', {'start': 0.5}),
            ('source_start', {'source_start': 1.0}),
            ('duration', {'duration': 3.0}),
            ('file', {'file': next_file}),
            ('slot', {'slot': 'audio5'}),
        ]
        for label, patch in cases:
            with self.subTest(field=label):
                self.rev = {'project': 1, 'snapshot': 1}
                self.doc['timeline'] = {
                    'version': 1,
                    'requires': ['box-audio-windows-1'],
                    'boxes': [
                        {'id': 'b1', 'frames': 96, 'exact': True, 'seed': 1, 'prompt': 'Scene'},
                    ],
                    'audio_clips': [
                        {
                            'id': 'ac1',
                            'slot': 'audio4',
                            'file': copy.deepcopy(base_file),
                            'start': 0.0,
                            'source_start': 0.0,
                            'duration': 4.0,
                            'box_windows': {
                                'version': 1,
                                'source': {'file': copy.deepcopy(base_file)},
                                'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 4.0},
                                'by_box': {'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 4.0}},
                            },
                        },
                    ],
                }
                res = self.tools.h3_timeline_edit(
                    self.target,
                    {'project': 1, 'snapshot': 1},
                    [TimelineOperation(op='upsert_audio_clip', audio_clip_id='ac1', audio_clip=patch)],
                )
                saved = json.loads(res['document_json'])['timeline']
                clip = saved['audio_clips'][0]
                self.assertNotIn('box_windows', clip)
                self.assertNotIn('box-audio-windows-1', saved.get('requires', []))
                self.assertEqual(res['reconciliation'], {'audio_windows': {'unlocked': ['ac1']}})

    def test_upsert_audio_clip_preserves_box_windows_on_non_placement_edits(self):
        bw = {
            'version': 1,
            'source': {'source': 'audio1'},
            'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 4.0},
            'by_box': {'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 4.0}},
        }
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['box-audio-windows-1'],
            'boxes': [
                {'id': 'b1', 'frames': 96, 'exact': True, 'seed': 1, 'prompt': 'Scene'},
            ],
            'audio_clips': [
                {
                    'id': 'ac1',
                    'slot': 'audio1',
                    'start': 0.0,
                    'source_start': 0.0,
                    'duration': 4.0,
                    'box_windows': copy.deepcopy(bw),
                },
            ],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(
                    op='upsert_audio_clip',
                    audio_clip_id='ac1',
                    audio_slot='audio1',
                    audio_clip={
                        'volume': 0.75,
                        'mute': False,
                        'solo': True,
                        'through_bridges': True,
                        'start': 0.0,
                    },
                ),
            ],
        )
        saved = json.loads(res['document_json'])['timeline']
        clip = saved['audio_clips'][0]
        self.assertEqual(clip['box_windows'], bw)
        self.assertIn('box-audio-windows-1', saved.get('requires', []))
        self.assertIn('audio-through-bridges-1', saved.get('requires', []))
        self.assertNotIn('reconciliation', res)

    def test_upsert_audio_clip_validates_explicit_box_windows_and_rejects_invalid(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['box-audio-windows-1'],
            'boxes': [
                {'id': 'b1', 'frames': 96, 'exact': True, 'seed': 1, 'prompt': 'Scene'},
            ],
            'audio_clips': [
                {
                    'id': 'ac1',
                    'slot': 'audio1',
                    'start': 0.0,
                    'source_start': 0.0,
                    'duration': 4.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio1'},
                        'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 4.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 4.0}},
                    },
                },
            ],
        }
        invalid_payloads = [
            (
                'unknown_box',
                {
                    'start': 1.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio1'},
                        'placement': {'start': 1.0, 'source_start': 0.0, 'duration': 4.0},
                        'by_box': {'missing_box': {'offset': 0.0, 'source_start': 0.0, 'duration': 2.0}},
                    },
                },
            ),
            (
                'placement_mismatch',
                {
                    'start': 1.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio1'},
                        'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 4.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 4.0}},
                    },
                },
            ),
            (
                'source_mismatch',
                {
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio2'},
                        'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 4.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 4.0}},
                    },
                },
            ),
            (
                'outside_source_selection',
                {
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio1'},
                        'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 4.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 3.0, 'duration': 2.0}},
                    },
                },
            ),
        ]
        for label, payload in invalid_payloads:
            with self.subTest(case=label):
                with self.assertRaises(StudioError) as ctx:
                    self.tools.h3_timeline_edit(
                        self.target,
                        {'project': 1, 'snapshot': 1},
                        [TimelineOperation(op='upsert_audio_clip', audio_clip_id='ac1', audio_clip=payload)],
                    )
                self.assertEqual(ctx.exception.code, 'invalid_arguments')
                # Saved timeline was not mutated.
                self.assertEqual(self.doc['timeline']['audio_clips'][0]['start'], 0.0)

        # Valid replacement box_windows alongside placement change succeeds and keeps lock.
        valid_bw = {
            'version': 1,
            'source': {'source': 'audio1'},
            'placement': {'start': 1.0, 'source_start': 2.0, 'duration': 3.0},
            'by_box': {'b1': {'offset': 1.0, 'source_start': 2.0, 'duration': 3.0}},
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(
                    op='upsert_audio_clip',
                    audio_clip_id='ac1',
                    audio_clip={
                        'start': 1.0,
                        'source_start': 2.0,
                        'duration': 3.0,
                        'box_windows': valid_bw,
                    },
                ),
            ],
        )
        saved = json.loads(res['document_json'])['timeline']
        self.assertEqual(saved['audio_clips'][0]['box_windows'], valid_bw)
        self.assertIn('box-audio-windows-1', saved.get('requires', []))
        self.assertNotIn('reconciliation', res)

    def test_remove_audio_clip_cleans_up_box_audio_windows_requires(self):
        self.doc['timeline'] = {
            'version': 1,
            'requires': ['box-audio-windows-1'],
            'boxes': [
                {'id': 'b1', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'One'},
            ],
            'audio_clips': [
                {
                    'id': 'ac1',
                    'slot': 'audio1',
                    'start': 0.0,
                    'source_start': 0.0,
                    'duration': 2.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio1'},
                        'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 2.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 2.0}},
                    },
                },
                {
                    'id': 'ac2',
                    'slot': 'audio2',
                    'start': 0.0,
                    'source_start': 0.0,
                    'duration': 2.0,
                    'box_windows': {
                        'version': 1,
                        'source': {'source': 'audio2'},
                        'placement': {'start': 0.0, 'source_start': 0.0, 'duration': 2.0},
                        'by_box': {'b1': {'offset': 0.0, 'source_start': 0.0, 'duration': 2.0}},
                    },
                },
            ],
        }
        res1 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [TimelineOperation(op='remove_audio_clip', audio_clip_id='ac1')],
        )
        saved1 = json.loads(res1['document_json'])['timeline']
        self.assertIn('box-audio-windows-1', saved1.get('requires', []))

        res2 = self.tools.h3_timeline_edit(
            self.target,
            {'project': 2, 'snapshot': 1},
            [TimelineOperation(op='remove_audio_clip', audio_slot='audio2')],
        )
        saved2 = json.loads(res2['document_json'])['timeline']
        self.assertNotIn('box-audio-windows-1', saved2.get('requires', []))

