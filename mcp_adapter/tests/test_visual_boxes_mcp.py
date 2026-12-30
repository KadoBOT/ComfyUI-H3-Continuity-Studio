import copy
import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import StudioTools, Target, TimelineOperation
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


def _change_box(box_id: int = 1, frame: int = 10, note: str = 'remove duplicate figure') -> dict:
    return {
        'id': box_id,
        'intent': 'change',
        'note': note,
        'keyframes': [
            {'frame': frame, 'bbox': [0.2, 0.2, 0.15, 0.5], 'visible': True},
        ],
    }


def _keep_box(box_id: int = 2, frame: int = 10, note: str = 'keep distant silhouette') -> dict:
    return {
        'id': box_id,
        'intent': 'keep',
        'note': note,
        'keyframes': [
            {'frame': frame, 'bbox': [0.6, 0.3, 0.08, 0.2], 'visible': True},
        ],
    }


class VisualBoxesMcpTests(unittest.TestCase):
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
            'title': 'Visual Boxes Test',
            'sequence': 'boxes_seq',
            'settings': {'width': 768, 'height': 448},
            'timeline': {
                'version': 1,
                'boxes': [{'id': 'b1', 'frames': 90, 'prompt': 'Street scene'}],
                'bridges': [],
            },
            'extra_widgets': {},
        }
        self.context = {
            'name': 'boxes_seq',
            'project_id': 'p1',
            'timeline': copy.deepcopy(self.doc['timeline']),
            'settings': copy.deepcopy(self.doc['settings']),
            'story_settings': {},
            'workflow': {'ui': {'nodes': []}, 'api': {}},
            'prompt': {},
            'fields': {},
            'timeline_node': '2',
        }
        self.host.routes[('POST', '/h3c/agent/projects/context')] = (200, self.context)
        self.host.routes[('POST', '/h3c/agent/projects/read')] = lambda r: (200, {
            'target': self.target.wire(),
            'revision': copy.deepcopy(self.rev),
            'document_json': json.dumps(self.doc),
        })

        def save(request):
            body = json.loads(request['body'])
            self.doc = body['document']
            self.rev['project'] += 1
            return 200, {
                'target': self.target.wire(),
                'revision': copy.deepcopy(self.rev),
                'document_json': json.dumps(self.doc),
            }

        self.host.routes[('POST', '/h3c/agent/projects/save')] = save

    def test_story_run_expand_and_story_draft_chunk_edit_forward_visual_boxes(self):
        boxes = [_change_box(1, frame=12), _keep_box(2, frame=12)]
        self.host.routes[('POST', '/h3c/story/expand')] = (200, {'ok': True, 'job': 'job-expand-vb'})
        self.host.routes[('POST', '/h3c/story/chunk-edit')] = (
            200,
            {'ok': True, 'prompt': 'Empty near-left sidewalk, distant figure under streetlamp.'},
        )

        expand_res = self.tools.h3_story_run(
            'expand',
            self.target,
            copy.deepcopy(self.rev),
            'expand-vb-1',
            box_id='b1',
            instruction='Remove the foreground duplicate.',
            visual_boxes=boxes,
            chunk_media_mode='keyframes',
        )
        self.assertEqual(expand_res['state'], 'accepted')
        expand_posted = json.loads(
            next(r['body'] for r in reversed(self.host.requests) if r['path'] == '/h3c/story/expand')
        )
        self.assertEqual(expand_posted['visual_boxes'], boxes)
        self.assertEqual(expand_posted['chunk_media_mode'], 'keyframes')

        draft_res = self.tools.h3_story_draft(
            'chunk_edit',
            self.target,
            copy.deepcopy(self.rev),
            instruction='Remove foreground duplicate.',
            box_id='b1',
            in_frame=0,
            out_frame=48,
            visual_boxes=boxes,
            chunk_media_mode='keyframes',
        )
        self.assertTrue(draft_res['ok'])
        draft_posted = json.loads(
            next(r['body'] for r in reversed(self.host.requests) if r['path'] == '/h3c/story/chunk-edit')
        )
        self.assertEqual(draft_posted['visual_boxes'], boxes)
        self.assertEqual(draft_posted['chunk_media_mode'], 'keyframes')

        # Client-side validation must fail without hitting the host
        self.host.requests.clear()
        invalid_cases = [
            # > 8 boxes
            [_change_box(i, frame=0) for i in range(1, 10)],
            # invalid intent
            [{'id': 1, 'intent': 'remove', 'keyframes': [{'frame': 0, 'bbox': [0.1, 0.1, 0.2, 0.2], 'visible': True}]}],
            # zero visible keyframes
            [{'id': 1, 'intent': 'change', 'keyframes': [{'frame': 0, 'bbox': [0.1, 0.1, 0.2, 0.2], 'visible': False}]}],
            # note > 200 chars
            [_change_box(1, frame=0, note='x' * 201)],
            # non-ascending keyframe frames
            [{
                'id': 1,
                'intent': 'change',
                'keyframes': [
                    {'frame': 10, 'bbox': [0.1, 0.1, 0.2, 0.2], 'visible': True},
                    {'frame': 10, 'bbox': [0.2, 0.1, 0.2, 0.2], 'visible': True},
                ],
            }],
            # bbox too small
            [{'id': 1, 'intent': 'change', 'keyframes': [{'frame': 0, 'bbox': [0.1, 0.1, 0.005, 0.2], 'visible': True}]}],
            # > MAX_VISUAL_BOX_KEYFRAMES keyframes on one box
            [{
                'id': 1,
                'intent': 'change',
                'keyframes': [
                    {'frame': f, 'bbox': [0.1, 0.1, 0.2, 0.2], 'visible': True}
                    for f in range(513)
                ],
            }],
        ]
        for idx, bad_boxes in enumerate(invalid_cases):
            with self.subTest(tool='h3_story_run', case=idx):
                with self.assertRaises(StudioError) as ctx:
                    self.tools.h3_story_run(
                        'expand',
                        self.target,
                        copy.deepcopy(self.rev),
                        f'bad-expand-{idx}',
                        box_id='b1',
                        visual_boxes=bad_boxes,
                    )
                self.assertEqual(ctx.exception.code, 'invalid_arguments')
            with self.subTest(tool='h3_story_draft', case=idx):
                with self.assertRaises(StudioError) as ctx:
                    self.tools.h3_story_draft(
                        'chunk_edit',
                        self.target,
                        copy.deepcopy(self.rev),
                        box_id='b1',
                        visual_boxes=bad_boxes,
                    )
                self.assertEqual(ctx.exception.code, 'invalid_arguments')
        self.assertEqual(self.host.requests, [])

    def test_mcp_lock_to_boxes_requires_change_box_and_clears_on_false(self):
        mask_calls = []
        compiled_mask = {
            'file': {'filename': 'mask_compiled_01.png', 'subfolder': 'h3_previews', 'type': 'output'},
            'feather_px': 16.0,
            'invert': False,
            'bbox': [0.2, 0.2, 0.15, 0.5],
            'keyframes': [{'frame': 10, 'tx': 0.0, 'ty': 0.0, 'sx': 1.0, 'sy': 1.0, 'rot_deg': 0.0}],
        }

        def mask_from_boxes(request):
            payload = json.loads(request['body'])
            mask_calls.append(payload)
            return 200, {'ok': True, 'spatial_mask': copy.deepcopy(compiled_mask)}

        self.host.routes[('POST', '/h3c/patches/mask-from-boxes')] = mask_from_boxes

        boxes = [_change_box(1, frame=10), _keep_box(2, frame=10)]
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='add_patch',
                    box_id='b1',
                    patch={
                        'id': 'p1',
                        'kind': 'ai_chunk',
                        'in_frame': 0,
                        'out_frame': 30,
                        'visual_boxes': boxes,
                        'lock_to_boxes': True,
                    },
                ),
            ],
        )
        self.assertEqual(len(mask_calls), 1)
        self.assertEqual(mask_calls[0]['width'], 768)
        self.assertEqual(mask_calls[0]['height'], 448)
        self.assertEqual(mask_calls[0]['in_frame'], 0)
        self.assertEqual(mask_calls[0]['out_frame'], 30)
        self.assertEqual(mask_calls[0]['visual_boxes'], boxes)

        saved = json.loads(res['document_json'])
        saved_patch = saved['timeline']['boxes'][0]['patches'][0]
        self.assertTrue(saved_patch['lock_to_boxes'])
        self.assertEqual(saved_patch['visual_boxes'], boxes)
        self.assertEqual(saved_patch['spatial_mask'], compiled_mask)

        # lock_to_boxes=True with only "keep" boxes must fail with invalid_arguments
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [
                    TimelineOperation(
                        op='add_patch',
                        box_id='b1',
                        patch={
                            'id': 'p_keep_only',
                            'kind': 'ai_chunk',
                            'in_frame': 0,
                            'out_frame': 30,
                            'visual_boxes': [_keep_box(1, frame=5)],
                            'lock_to_boxes': True,
                        },
                    ),
                ],
            )
        self.assertEqual(ctx.exception.code, 'invalid_arguments')

        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [
                    TimelineOperation(
                        op='update_patch',
                        box_id='b1',
                        patch_id='p1',
                        patch={
                            'visual_boxes': [_keep_box(1, frame=5)],
                            'lock_to_boxes': True,
                        },
                    ),
                ],
            )
        self.assertEqual(ctx.exception.code, 'invalid_arguments')

        # lock_to_boxes=True or visual_boxes on audio_patch must fail with invalid_arguments
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [
                    TimelineOperation(
                        op='add_patch',
                        box_id='b1',
                        patch={
                            'id': 'p_audio',
                            'kind': 'audio_patch',
                            'in_frame': 0,
                            'out_frame': 30,
                            'visual_boxes': [_change_box(1, frame=5)],
                            'lock_to_boxes': True,
                        },
                    ),
                ],
            )
        self.assertEqual(ctx.exception.code, 'invalid_arguments')

        # No extra mask-from-boxes calls from any of the rejected operations
        self.assertEqual(len(mask_calls), 1)

        # update_patch with lock_to_boxes=False (no new spatial_mask) clears spatial_mask while keeping visual_boxes
        unlocked = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='update_patch',
                    box_id='b1',
                    patch_id='p1',
                    patch={'lock_to_boxes': False},
                ),
            ],
        )
        unlocked_patch = json.loads(unlocked['document_json'])['timeline']['boxes'][0]['patches'][0]
        self.assertFalse(unlocked_patch['lock_to_boxes'])
        self.assertIsNone(unlocked_patch['spatial_mask'])
        self.assertEqual(unlocked_patch['visual_boxes'], boxes)
        self.assertEqual(len(mask_calls), 1)

    def test_update_patch_recompiles_and_explicit_mask_skips_compile(self):
        mask_calls = []

        def mask_from_boxes(request):
            payload = json.loads(request['body'])
            mask_calls.append(payload)
            idx = len(mask_calls)
            return 200, {
                'ok': True,
                'spatial_mask': {
                    'file': {'filename': f'mask_compiled_{idx:02d}.png', 'subfolder': 'h3_previews', 'type': 'output'},
                    'feather_px': payload.get('feather_px', 16.0),
                    'invert': bool(payload.get('invert', False)),
                    'bbox': payload['visual_boxes'][0]['keyframes'][0]['bbox'],
                },
            }

        self.host.routes[('POST', '/h3c/patches/mask-from-boxes')] = mask_from_boxes

        # keyframe_chunk with lock_to_boxes=True compiles via host
        res1 = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='add_patch',
                    box_id='b1',
                    patch={
                        'id': 'kf1',
                        'kind': 'keyframe_chunk',
                        'in_frame': 0,
                        'out_frame': 40,
                        'visual_boxes': [_change_box(1, frame=8)],
                        'lock_to_boxes': True,
                    },
                ),
            ],
        )
        p1 = json.loads(res1['document_json'])['timeline']['boxes'][0]['patches'][0]
        self.assertEqual(len(mask_calls), 1)
        self.assertEqual(p1['spatial_mask']['file']['filename'], 'mask_compiled_01.png')

        # Updating visual_boxes on an already box-locked patch recompiles automatically
        moved_boxes = [{
            'id': 1,
            'intent': 'change',
            'note': 'moved target',
            'keyframes': [
                {'frame': 8, 'bbox': [0.25, 0.2, 0.15, 0.5], 'visible': True},
                {'frame': 30, 'bbox': [0.40, 0.2, 0.15, 0.5], 'visible': True},
            ],
        }]
        res2 = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='update_patch',
                    box_id='b1',
                    patch_id='kf1',
                    patch={'visual_boxes': moved_boxes},
                ),
            ],
        )
        p2 = json.loads(res2['document_json'])['timeline']['boxes'][0]['patches'][0]
        self.assertEqual(len(mask_calls), 2)
        self.assertEqual(p2['spatial_mask']['file']['filename'], 'mask_compiled_02.png')
        self.assertEqual(p2['visual_boxes'], moved_boxes)

        # Explicit spatial_mask passed alongside lock_to_boxes=True skips /h3c/patches/mask-from-boxes
        explicit_mask = {
            'file': {'filename': 'mask_explicit.png', 'subfolder': 'h3_previews', 'type': 'output'},
            'feather_px': 8,
            'invert': False,
        }
        res3 = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='update_patch',
                    box_id='b1',
                    patch_id='kf1',
                    patch={'lock_to_boxes': True, 'spatial_mask': explicit_mask},
                ),
            ],
        )
        p3 = json.loads(res3['document_json'])['timeline']['boxes'][0]['patches'][0]
        self.assertEqual(len(mask_calls), 2)
        self.assertEqual(p3['spatial_mask']['file']['filename'], 'mask_explicit.png')

    def test_delete_box_evicts_pending_box_mask_compile_targets_and_sliver_clamps(self):
        from h3c_mcp.visual_boxes import MIN_BOX_SIZE, validate_visual_boxes

        # Boundary-sliver bbox strictly closes within [0, 1]
        sliver = validate_visual_boxes([{
            'id': 1,
            'intent': 'change',
            'note': 'sliver',
            'keyframes': [{'frame': 5, 'bbox': [0.99005, 0.99005, 0.01, 0.01], 'visible': True}],
        }])
        sx, sy, sw, sh = sliver[0]['keyframes'][0]['bbox']
        self.assertGreaterEqual(sx, 0.0)
        self.assertGreaterEqual(sy, 0.0)
        self.assertGreaterEqual(sw, MIN_BOX_SIZE)
        self.assertGreaterEqual(sh, MIN_BOX_SIZE)
        self.assertLessEqual(sx + sw, 1.0)
        self.assertLessEqual(sy + sh, 1.0)

        # Compound [add_patch(..., lock_to_boxes=True), delete_box(box_id)] must NOT call /h3c/patches/mask-from-boxes
        mask_calls = []

        def mask_from_boxes(request):
            mask_calls.append(json.loads(request['body']))
            return 200, {'ok': True, 'spatial_mask': {'file': {'filename': 'orphan.png', 'subfolder': '', 'type': 'output'}}}

        self.host.routes[('POST', '/h3c/patches/mask-from-boxes')] = mask_from_boxes

        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='add_patch',
                    box_id='b1',
                    patch={
                        'id': 'p_orphan',
                        'kind': 'ai_chunk',
                        'in_frame': 0,
                        'out_frame': 30,
                        'visual_boxes': [_change_box(1, frame=10)],
                        'lock_to_boxes': True,
                    },
                ),
                TimelineOperation(op='delete_box', box_id='b1'),
            ],
        )
        saved = json.loads(res['document_json'])
        self.assertEqual(saved['timeline']['boxes'], [])
        self.assertEqual(mask_calls, [])


if __name__ == '__main__':
    unittest.main()
