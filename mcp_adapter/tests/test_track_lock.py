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


if __name__ == '__main__':
    unittest.main()
