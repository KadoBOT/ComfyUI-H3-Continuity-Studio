from __future__ import annotations

import copy
import unittest

from h3c_mcp.tools.timeline import TimelineOperation, apply_timeline_operations
from h3c_mcp.transport import StudioError


def _sample_doc() -> dict:
    return {
        'name': 'Track Lock Test',
        'settings': {'width': 832, 'height': 480, 'fps': 24},
        'timeline': {
            'version': 1,
            'requires': ['video-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
                {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
                {'id': 'a1', 'type': 'audio', 'name': 'Audio 1'},
                {'id': 't1', 'type': 'text', 'name': 'Text 1'},
            ],
            'boxes': [
                {'id': 'b1', 'track': 'v1', 'start': 0, 'frames': 48, 'cut': True, 'prompt': 'first', 'seed': 1},
                {'id': 'b2', 'track': 'v2', 'start': 0, 'frames': 48, 'cut': True, 'prompt': 'second', 'seed': 2},
            ],
            'audio_clips': [
                {'id': 'ac1', 'track': 'a1', 'slot': 'audio4', 'file': 'voice.wav', 'start': 0.0, 'source_start': 0.0, 'duration': 4.0, 'locked': True},
            ],
        },
    }


class TrackLockMcpTests(unittest.TestCase):
    def test_set_track_lock_persists_true_and_omits_false(self):
        doc = _sample_doc()
        applied = apply_timeline_operations(
            doc,
            [TimelineOperation(op='set_track_lock', track_id='v1', locked=True)],
        )
        self.assertEqual(applied, ['set_track_lock:v1:locked'])
        self.assertTrue(doc['timeline']['tracks'][0]['locked'])
        self.assertNotIn('locked', doc['timeline']['tracks'][1])

        applied2 = apply_timeline_operations(
            doc,
            [TimelineOperation(op='set_track_lock', track_id='v1', locked=False)],
        )
        self.assertEqual(applied2, ['set_track_lock:v1:unlocked'])
        self.assertNotIn('locked', doc['timeline']['tracks'][0])

    def test_locked_tracks_block_mutations_and_allow_after_unlock(self):
        doc = _sample_doc()
        apply_timeline_operations(
            doc,
            [
                TimelineOperation(op='set_track_lock', track_id='v1', locked=True),
                TimelineOperation(op='set_track_lock', track_id='a1', locked=True),
            ],
        )

        # Box mutations on locked track v1 fail with code='track_locked', status=409
        for op in (
            TimelineOperation(op='upsert_box', box_id='b1', box={'prompt': 'edited'}),
            TimelineOperation(op='upsert_box', box_id='b3', box={'track': 'v1', 'start': 48, 'frames': 48, 'prompt': 'new'}),
            TimelineOperation(op='delete_box', box_id='b1'),
            TimelineOperation(op='trim_box', box_id='b1', trim_in=4),
            TimelineOperation(op='retime_box', box_id='b1', speed=2.0),
            TimelineOperation(op='split_box', box_id='b1', frame=24),
        ):
            trial = copy.deepcopy(doc)
            with self.assertRaises(StudioError) as ctx:
                apply_timeline_operations(trial, [op])
            self.assertEqual(ctx.exception.code, 'track_locked', op.op)
            self.assertEqual(ctx.exception.status, 409, op.op)

        # Audio timing edit or deletion on locked track a1 fails with track_locked
        with self.assertRaises(StudioError) as ctx:
            apply_timeline_operations(copy.deepcopy(doc), [TimelineOperation(op='remove_audio_clip', audio_slot='audio4')])
        self.assertEqual(ctx.exception.code, 'track_locked')

        with self.assertRaises(StudioError) as ctx:
            apply_timeline_operations(
                copy.deepcopy(doc),
                [TimelineOperation(op='upsert_audio_clip', audio_slot='audio4', audio_clip={'start': 1.0})],
            )
        self.assertEqual(ctx.exception.code, 'track_locked')

        # Audio auditioning (muted/solo) succeeds on locked audio track a1
        audition_doc = copy.deepcopy(doc)
        apply_timeline_operations(
            audition_doc,
            [TimelineOperation(op='upsert_audio_clip', audio_slot='audio4', audio_clip={'muted': True})],
        )
        self.assertTrue(audition_doc['timeline']['audio_clips'][0]['muted'])
        self.assertTrue(audition_doc['timeline']['audio_clips'][0]['locked'])

        # Editing unlocked track v2 succeeds
        apply_timeline_operations(
            doc,
            [TimelineOperation(op='upsert_box', box_id='b2', box={'prompt': 'edited v2'})],
        )
        self.assertEqual(doc['timeline']['boxes'][1]['prompt'], 'edited v2')

        # Unlocking v1 in the same batch before editing succeeds
        apply_timeline_operations(
            doc,
            [
                TimelineOperation(op='set_track_lock', track_id='v1', locked=False),
                TimelineOperation(op='upsert_box', box_id='b1', box={'prompt': 'edited v1'}),
            ],
        )
        self.assertEqual(doc['timeline']['boxes'][0]['prompt'], 'edited v1')

    def test_nested_bridge_and_cut_transition_before_targets_are_guarded(self):
        doc = _sample_doc()
        doc['timeline']['boxes'][0]['frames'] = 56
        doc['timeline']['boxes'][1]['frames'] = 56
        doc['timeline']['boxes'].append(
            {'id': 'b1b', 'track': 'v1', 'start': 56, 'frames': 56, 'cut': True, 'prompt': 'second on v1', 'seed': 3}
        )
        doc['timeline']['boxes'].append(
            {'id': 'b2b', 'track': 'v2', 'start': 56, 'frames': 56, 'cut': True, 'prompt': 'second on v2', 'seed': 4}
        )
        apply_timeline_operations(
            doc,
            [TimelineOperation(op='set_track_lock', track_id='v1', locked=True)],
        )

        # Nested bridge.before on locked track v1 must fail with track_locked
        with self.assertRaises(StudioError) as ctx:
            apply_timeline_operations(
                copy.deepcopy(doc),
                [TimelineOperation(op='upsert_bridge', bridge={'before': 'b1b', 'mode': 'edit', 'left': 12, 'right': 12})],
            )
        self.assertEqual(ctx.exception.code, 'track_locked')
        self.assertEqual(ctx.exception.status, 409)

        # Nested cut_transition.before on locked track v1 must fail with track_locked
        with self.assertRaises(StudioError) as ctx:
            apply_timeline_operations(
                copy.deepcopy(doc),
                [TimelineOperation(op='upsert_cut_transition', cut_transition={'before': 'b1b', 'type': 'cross_dissolve', 'frames': 12})],
            )
        self.assertEqual(ctx.exception.code, 'track_locked')
        self.assertEqual(ctx.exception.status, 409)

        # Nested bridge.before and cut_transition.before on unlocked track v2 succeed
        unlocked_doc = copy.deepcopy(doc)
        apply_timeline_operations(
            unlocked_doc,
            [TimelineOperation(op='upsert_bridge', bridge={'before': 'b2b', 'mode': 'edit', 'left': 12, 'right': 12, 'bypass': True})],
        )
        self.assertEqual(unlocked_doc['timeline']['bridges'][0]['before'], 'b2b')

        apply_timeline_operations(
            unlocked_doc,
            [TimelineOperation(op='upsert_cut_transition', cut_transition={'before': 'b2b', 'type': 'cross_dissolve', 'frames': 12})],
        )
        self.assertEqual(unlocked_doc['timeline']['cut_transitions'][0]['before'], 'b2b')

    def test_remove_cast_entity_blocked_when_referenced_by_locked_track_clip(self):
        doc = _sample_doc()
        doc['timeline']['bible'] = {'entities': [{'id': 'e1', 'kind': 'character', 'name': 'Hero'}]}
        doc['timeline']['boxes'][0]['cast'] = {'hero': 'e1'}
        apply_timeline_operations(
            doc,
            [TimelineOperation(op='set_track_lock', track_id='v1', locked=True)],
        )
        with self.assertRaises(StudioError) as ctx:
            apply_timeline_operations(
                copy.deepcopy(doc),
                [TimelineOperation(op='remove_cast_entity', entity_id='e1')],
            )
        self.assertEqual(ctx.exception.code, 'track_locked')
        self.assertEqual(ctx.exception.status, 409)

    def test_set_loop_checks_last_clip_index_and_cross_clip_locked_loop_flag(self):
        # Case 1: b1 on locked v1 ends at frame 120 (latest clip), while boxes[-1] (b2 on unlocked v2) ends at 48.
        doc = _sample_doc()
        doc['timeline']['boxes'][0]['start'] = 72
        doc['timeline']['boxes'][0]['frames'] = 48
        doc['timeline']['boxes'][1]['start'] = 0
        doc['timeline']['boxes'][1]['frames'] = 48
        apply_timeline_operations(
            doc,
            [TimelineOperation(op='set_track_lock', track_id='v1', locked=True)],
        )
        with self.assertRaises(StudioError) as ctx:
            apply_timeline_operations(
                copy.deepcopy(doc),
                [TimelineOperation(op='set_loop', loop=True)],
            )
        self.assertEqual(ctx.exception.code, 'track_locked')
        self.assertEqual(ctx.exception.status, 409)

        # Case 2: set_loop(box_id='b2', loop=True) on unlocked v2 would clear loop_to_start on locked v1 box b1.
        doc2 = _sample_doc()
        doc2['timeline']['boxes'][0]['start'] = 0
        doc2['timeline']['boxes'][0]['frames'] = 48
        doc2['timeline']['boxes'][0]['loop_to_start'] = True
        doc2['timeline']['boxes'][1]['start'] = 48
        doc2['timeline']['boxes'][1]['frames'] = 48
        apply_timeline_operations(
            doc2,
            [TimelineOperation(op='set_track_lock', track_id='v1', locked=True)],
        )
        with self.assertRaises(StudioError) as ctx2:
            apply_timeline_operations(
                copy.deepcopy(doc2),
                [TimelineOperation(op='set_loop', box_id='b2', loop=True)],
            )
        self.assertEqual(ctx2.exception.code, 'track_locked')
        self.assertEqual(ctx2.exception.status, 409)


if __name__ == '__main__':
    unittest.main()
