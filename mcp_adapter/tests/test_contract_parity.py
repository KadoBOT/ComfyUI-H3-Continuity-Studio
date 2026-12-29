"""Offline contract parity tests between backend schemas/routes and MCP adapter tools."""
from __future__ import annotations

import ast
import copy
import json
import tempfile
import typing
import unittest
from pathlib import Path

import anyio

from h3c_mcp.context import JobHandle, Target
from h3c_mcp.server import create_server
from h3c_mcp.tools import StudioTools, TimelineOperation, get_tool_definitions
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio

ROOT = Path(__file__).resolve().parents[2]
DELIVERY_PATH = ROOT / 'h3_continuity' / 'delivery.py'


def _extract_backend_delivery_profile_ids() -> set[str]:
    """Parse DELIVERY_PROFILES keys via AST without importing av/ComfyUI."""
    tree = ast.parse(DELIVERY_PATH.read_text(encoding='utf-8'), filename=str(DELIVERY_PATH))
    for node in tree.body:
        target_names: list[str] = []
        if isinstance(node, ast.Assign):
            target_names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_names = [node.target.id]
            value = node.value
        else:
            continue
        if 'DELIVERY_PROFILES' in target_names and isinstance(value, ast.Dict):
            return {
                k.value
                for k in value.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
    raise AssertionError('Could not locate DELIVERY_PROFILES in h3_continuity/delivery.py')


def _extract_literal_values(annotation) -> list[str]:
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        return [str(v) for v in typing.get_args(annotation)]
    if origin is not None:
        out: list[str] = []
        for arm in typing.get_args(annotation):
            out.extend(_extract_literal_values(arm))
        return out
    return []


class ExportAndJobContractParityTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.client = StudioClient(self.host.url, timeout=5.0, roots=[Path(self.directory.name)])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, Path(self.directory.name))
        self.native_target = Target(kind='native', project_id='p1', timeline_node='2')
        self.managed_target = Target(kind='managed', id='proj-123')
        self.native_rev = {'project': 1, 'snapshot': 1}
        self.managed_rev = {'project': 3}

        context_resp = {
            'ok': True,
            'name': 'parity_seq',
            'project_id': 'p1',
            'timeline': {'version': 1, 'boxes': [{'id': 'b1', 'frames': 48, 'seed': 1, 'prompt': 'A'}]},
            'settings': {'width': 1280, 'height': 720},
            'story_settings': {},
            'workflow': {'ui': {'nodes': []}, 'api': {}},
            'prompt': {},
            'outputs': [],
            'fields': {},
            'timeline_node': '2',
        }
        self.host.routes[('POST', '/h3c/agent/projects/context')] = (200, context_resp)
        self.host.routes[('POST', '/h3c/timeline/video/build')] = lambda req: (200, {'ok': True, 'echo': json.loads(req['body'])})
        self.host.routes[('POST', '/h3c/timeline/export/stems')] = lambda req: (200, {'ok': True, 'echo': json.loads(req['body'])})
        self.host.routes[('POST', '/h3c/api/v1/projects/proj-123/export')] = lambda req: (200, {'api_version': 1, 'echo': json.loads(req['body'])})

    def test_delivery_profiles_literal_matches_backend_canonical_ids_plus_alias(self):
        backend_profiles = _extract_backend_delivery_profile_ids()
        defn = get_tool_definitions()['h3_timeline_build_video']
        hints = typing.get_type_hints(defn.func)
        mcp_profiles = set(_extract_literal_values(hints['profile']))
        self.assertTrue(
            backend_profiles.issubset(mcp_profiles),
            f'Missing backend delivery profiles in h3_timeline_build_video: {sorted(backend_profiles - mcp_profiles)}',
        )
        self.assertIn('dnxhr_mov', mcp_profiles)
        self.assertIn('dnxhr_hq_mov', mcp_profiles)

    def test_mcp_tool_schemas_advertise_parity_parameters(self):
        server = create_server(self.client)
        tools_by_name = {tool.name: tool for tool in anyio.run(server.list_tools)}

        build_props = tools_by_name['h3_timeline_build_video'].input_schema['properties']
        self.assertIn('audio_clip_protection', build_props)
        profile_schema_json = json.dumps(build_props['profile'])
        self.assertIn('dnxhr_mov', profile_schema_json)
        self.assertIn('dnxhr_hq_mov', profile_schema_json)

        stems_props = tools_by_name['h3_export_stems'].input_schema['properties']
        self.assertIn('audio_clip_protection', stems_props)

        resume_props = tools_by_name['h3_resume_job'].input_schema['properties']
        self.assertIn('skip_failed', resume_props)

    def test_build_video_dnxhr_mov_and_audio_clip_protection_native_and_managed(self):
        native_res = self.tools.h3_timeline_build_video(
            self.native_target,
            self.native_rev,
            quality='master',
            profile='dnxhr_mov',
            audio_clip_protection=False,
        )
        self.assertEqual(native_res['echo']['profile'], 'dnxhr_mov')
        self.assertIs(native_res['echo']['audio_clip_protection'], False)

        legacy_res = self.tools.h3_timeline_build_video(
            self.native_target,
            self.native_rev,
            quality='master',
            profile='dnxhr_hq_mov',
            audio_clip_protection=True,
        )
        self.assertEqual(legacy_res['echo']['profile'], 'dnxhr_hq_mov')
        self.assertIs(legacy_res['echo']['audio_clip_protection'], True)

        managed_res = self.tools.h3_timeline_build_video(
            self.managed_target,
            self.managed_rev,
            quality='master',
            profile='dnxhr_mov',
            audio_clip_protection=False,
        )
        self.assertEqual(managed_res['echo']['kind'], 'video')
        self.assertEqual(managed_res['echo']['profile'], 'dnxhr_mov')
        self.assertIs(managed_res['echo']['audio_clip_protection'], False)

    def test_export_stems_audio_clip_protection_native_and_managed(self):
        native_res = self.tools.h3_export_stems(
            self.native_target,
            self.native_rev,
            stem_format='wav',
            audio_clip_protection=False,
        )
        self.assertIs(native_res['echo']['audio_clip_protection'], False)

        managed_res = self.tools.h3_export_stems(
            self.managed_target,
            self.managed_rev,
            stem_format='flac',
            audio_clip_protection=False,
        )
        self.assertEqual(managed_res['echo']['kind'], 'stems')
        self.assertIs(managed_res['echo']['audio_clip_protection'], False)

    def test_resume_job_forwards_skip_failed_for_batch_handles(self):
        captured: list[dict] = []

        def handle_resume(req):
            payload = json.loads(req['body'])
            captured.append(payload)
            return 200, {'ok': True, 'batch': {'id': 'b-42', 'state': 'running'}, 'echo': payload}

        self.host.routes[('POST', '/h3c/timeline/batches/b-42/resume')] = handle_resume
        handle = JobHandle(kind='batch', id='b-42')

        res_default = self.tools.h3_resume_job(handle)
        self.assertTrue(res_default['ok'])
        self.assertEqual(captured[-1], {})

        res_skip = self.tools.h3_resume_job(handle, skip_failed=True)
        self.assertTrue(res_skip['ok'])
        self.assertEqual(captured[-1], {'skip_failed': True})


class TimelineEditContractParityTest(unittest.TestCase):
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
        self.save_calls = 0
        self.doc = {
            'title': 'Contract Parity',
            'sequence': 'parity_seq',
            'settings': {'width': 768, 'height': 448},
            'timeline': {
                'version': 1,
                'boxes': [
                    {'id': 'b1', 'frames': 90, 'seed': 1, 'prompt': 'Shot 1'},
                    {'id': 'b2', 'frames': 60, 'seed': 2, 'cut': True, 'prompt': 'Shot 2'},
                ],
                'bridges': [],
            },
            'extra_widgets': {},
        }
        self.host.routes[('POST', '/h3c/agent/projects/read')] = lambda _r: (200, {
            'target': self.target.wire(),
            'revision': copy.deepcopy(self.rev),
            'document_json': json.dumps(self.doc),
        })

        def save(request):
            self.save_calls += 1
            body = json.loads(request['body'])
            self.doc = body['document']
            self.rev['project'] += 1
            return 200, {
                'target': self.target.wire(),
                'revision': copy.deepcopy(self.rev),
                'document_json': json.dumps(self.doc),
            }

        self.host.routes[('POST', '/h3c/agent/projects/save')] = save

    def _assert_rejected_before_save(self, ops: list[TimelineOperation], msg_substr: str = ''):
        before = self.save_calls
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_timeline_edit(self.target, copy.deepcopy(self.rev), ops)
        self.assertEqual(ctx.exception.code, 'invalid_arguments')
        if msg_substr:
            self.assertIn(msg_substr, str(ctx.exception))
        self.assertEqual(self.save_calls, before, 'Invalid edit must fail before posting save')

    def test_spatial_mask_dilation_and_keyframes_validation(self):
        base_file = {'filename': 'mask_base.png', 'subfolder': 'h3_previews', 'type': 'output'}
        kf_file = {'filename': 'mask_kf2.png', 'subfolder': 'h3_previews', 'type': 'output'}

        # Valid keyframed mask with dilation_px succeeds
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='add_patch',
                    box_id='b1',
                    patch={
                        'id': 'p_mask',
                        'kind': 'ai_chunk',
                        'in_frame': 10,
                        'out_frame': 50,
                        'spatial_mask': {
                            'file': base_file,
                            'feather_px': 8,
                            'dilation_px': 12,
                            'keyframes': [
                                {'frame': 10, 'tx': 0.0, 'ty': 0.0, 'sx': 1.0, 'sy': 1.0, 'rot_deg': 0.0},
                                {'frame': 30, 'tx': 0.1, 'ty': -0.05, 'sx': 1.2, 'sy': 0.9, 'rot_deg': 5.0, 'file': kf_file},
                            ],
                        },
                    },
                ),
            ],
        )
        saved_patch = json.loads(res['document_json'])['timeline']['boxes'][0]['patches'][0]
        self.assertEqual(saved_patch['spatial_mask']['dilation_px'], 12)
        self.assertEqual(len(saved_patch['spatial_mask']['keyframes']), 2)

        # Invalid dilation_px cases
        for bad_dilation in (-1, 129, True, float('nan'), float('inf'), '12'):
            self._assert_rejected_before_save(
                [
                    TimelineOperation(
                        op='update_patch',
                        box_id='b1',
                        patch_id='p_mask',
                        patch={'spatial_mask': {'file': base_file, 'dilation_px': bad_dilation}},
                    )
                ],
                'dilation_px',
            )

        # Invalid keyframes cases
        bad_keyframes_cases = [
            ('not_a_list', 'keyframes'),
            ([{'frame': True}], 'frame'),
            ([{'frame': -1}], 'frame'),
            ([{'frame': 5}], 'within [10, 50)'),  # below in_frame
            ([{'frame': 50}], 'within [10, 50)'),  # at/above out_frame
            ([{'frame': 15}, {'frame': 15}], 'duplicate frame'),
            ([{'frame': 15, 'sx': 0}], 'sx'),
            ([{'frame': 15, 'sy': -0.5}], 'sy'),
            ([{'frame': 15, 'tx': float('nan')}], 'tx'),
            ([{'frame': 15, 'rot_deg': True}], 'rot_deg'),
            ([{'frame': 15, 'file': {'filename': '../evil.png', 'subfolder': 'h3_previews', 'type': 'output'}}], 'file'),
            ([{'frame': 15, 'file': {'filename': 'not_png.jpg', 'subfolder': '', 'type': 'input'}}], 'file'),
        ]
        for bad_kfs, expected_msg in bad_keyframes_cases:
            self._assert_rejected_before_save(
                [
                    TimelineOperation(
                        op='update_patch',
                        box_id='b1',
                        patch_id='p_mask',
                        patch={'spatial_mask': {'file': base_file, 'keyframes': bad_kfs}},
                    )
                ],
                expected_msg,
            )

    def test_patch_keyframe_guides_and_retouch_prompt_validation(self):
        good_img = {'filename': 'guide_1.png', 'subfolder': 'h3_previews', 'type': 'output'}
        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='add_patch',
                    box_id='b1',
                    patch={
                        'id': 'p_kf',
                        'kind': 'keyframe_chunk',
                        'in_frame': 10,
                        'out_frame': 40,
                        'keyframe_guides': [
                            {'frame': 10, 'image': good_img, 'retouch_prompt': 'Fix hat'},
                            {'frame': 25, 'image': None, 'retouch_prompt': 'Smooth coat'},
                        ],
                    },
                )
            ],
        )
        saved_patch = json.loads(res['document_json'])['timeline']['boxes'][0]['patches'][0]
        self.assertEqual(len(saved_patch['keyframe_guides']), 2)

        # Invalid keyframe_guides on add_patch / update_patch
        bad_guide_updates = [
            ({'keyframe_guides': 'bad'}, 'keyframe_guides'),
            ({'keyframe_guides': [{'frame': 9}]}, 'within [10, 40)'),
            ({'keyframe_guides': [{'frame': 40}]}, 'within [10, 40)'),
            ({'keyframe_guides': [{'frame': 12}, {'frame': 12}]}, 'duplicate frame'),
            ({'keyframe_guides': [{'frame': 12, 'retouch_prompt': 123}]}, 'retouch_prompt'),
            ({'keyframe_guides': [{'frame': 12, 'image': {'filename': '../bad.png', 'type': 'input'}}]}, 'image'),
            ({'guide_frame': 40}, 'guide_frame'),
            ({'guide_frame': False}, 'guide_frame'),
            ({'retouch_prompt': ['not', 'text']}, 'retouch_prompt'),
            ({'keyframe_image': {'filename': 'bad.jpg', 'subfolder': 'h3_previews', 'type': 'output'}}, 'keyframe_image'),
        ]
        for patch_update, expected_msg in bad_guide_updates:
            self._assert_rejected_before_save(
                [TimelineOperation(op='update_patch', box_id='b1', patch_id='p_kf', patch=patch_update)],
                expected_msg,
            )

    def test_upsert_box_validates_clip_edits_and_sets_requires(self):
        good_mask_file = {'filename': 'mask_ok.png', 'subfolder': 'h3_previews', 'type': 'output'}

        # Invalid patches, trims, freeze via upsert_box fail before saving
        invalid_boxes = [
            ({'frames': 60, 'trim_in': -1}, 'trim_in'),
            ({'frames': 60, 'trim_in': 60}, 'trim_in'),
            ({'frames': 60, 'trim_in': 20, 'trim_out': 20}, 'trim_out'),
            ({'frames': 60, 'trim_out': 61}, 'trim_out'),
            ({'frames': 60, 'freeze': 'not-a-dict'}, 'freeze'),
            ({'frames': 60, 'freeze': {'source_take': '', 'source_frame': 0}}, 'source_take'),
            ({'frames': 60, 'freeze': {'source_take': 't1', 'source_frame': -1}}, 'source_frame'),
            ({'frames': 60, 'freeze': {'source_take': 't1', 'source_frame': 0, 'frames': 0}}, 'freeze frames'),
            (
                {
                    'frames': 60,
                    'patches': [
                        {
                            'id': 'p1',
                            'kind': 'ai_chunk',
                            'in_frame': 0,
                            'out_frame': 20,
                            'spatial_mask': {'file': good_mask_file, 'dilation_px': 200},
                        }
                    ],
                },
                'dilation_px',
            ),
            (
                {
                    'frames': 60,
                    'patches': [
                        {
                            'id': 'p1',
                            'kind': 'keyframe_chunk',
                            'in_frame': 0,
                            'out_frame': 20,
                            'keyframe_guides': [{'frame': 25}],
                        }
                    ],
                },
                'within [0, 20)',
            ),
            (
                {
                    'frames': 60,
                    'patches': [
                        {'id': 'p1', 'kind': 'ai_chunk', 'in_frame': 0, 'out_frame': 30},
                        {'id': 'p2', 'kind': 'ai_chunk', 'in_frame': 20, 'out_frame': 40},
                    ],
                },
                'overlap',
            ),
        ]
        for bad_box, expected_msg in invalid_boxes:
            self._assert_rejected_before_save(
                [TimelineOperation(op='upsert_box', box_id='b_bad', box=bad_box)],
                expected_msg,
            )

        # Valid clip-edit fields via upsert_box add clip-edits-1 to timeline.requires
        for idx, extra_fields in enumerate(
            [
                {'trim_in': 4, 'trim_out': 40},
                {'freeze': {'source_take': 't1', 'source_frame': 5, 'frames': 24}},
                {'patches': [{'id': 'p1', 'kind': 'ai_chunk', 'in_frame': 0, 'out_frame': 20}]},
            ],
            1,
        ):
            self.doc['timeline'].pop('requires', None)
            res = self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [TimelineOperation(op='upsert_box', box_id=f'b_edit_{idx}', box={'frames': 60, **extra_fields})],
            )
            saved_tl = json.loads(res['document_json'])['timeline']
            self.assertIn('clip-edits-1', saved_tl.get('requires', []))

    def test_delete_box_prunes_cut_transitions_and_syncs_requires(self):
        # Add a cut transition before b2 and a LoRA override on b2
        res1 = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(
                    op='upsert_cut_transition',
                    box_id='b2',
                    transition_type='cross_dissolve',
                    transition_frames=12,
                ),
                TimelineOperation(
                    op='set_box_loras',
                    box_id='b2',
                    lora_overrides=[{'name': 'style.safetensors', 'strength_model': 0.8}],
                ),
            ],
        )
        tl1 = json.loads(res1['document_json'])['timeline']
        self.assertIn('cut-transitions-1', tl1.get('requires', []))
        self.assertIn('clip-loras-1', tl1.get('requires', []))
        self.assertEqual(len(tl1.get('cut_transitions', [])), 1)

        # Deleting b2 prunes the orphaned cut transition and removes both requires flags
        res2 = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [TimelineOperation(op='delete_box', box_id='b2')],
        )
        tl2 = json.loads(res2['document_json'])['timeline']
        self.assertNotIn('cut_transitions', tl2)
        self.assertNotIn('cut-transitions-1', tl2.get('requires', []))
        self.assertNotIn('clip-loras-1', tl2.get('requires', []))

    def test_add_marker_validates_non_negative_integer_frame(self):
        for bad_marker in (
            {'id': 'm1'},
            {'id': 'm1', 'frame': None},
            {'id': 'm1', 'frame': -1},
            {'id': 'm1', 'frame': True},
            {'id': 'm1', 'frame': 1.5},
            {'id': 'm1', 'frame': '12'},
        ):
            self._assert_rejected_before_save(
                [TimelineOperation(op='add_marker', marker=bad_marker)],
                'frame',
            )

        res = self.tools.h3_timeline_edit(
            self.target,
            copy.deepcopy(self.rev),
            [
                TimelineOperation(op='add_marker', marker={'id': 'm0', 'frame': 0, 'label': 'Start'}),
                TimelineOperation(op='add_marker', marker={'id': 'm1', 'frame': 24, 'label': 'Beat'}),
            ],
        )
        saved_tl = json.loads(res['document_json'])['timeline']
        self.assertEqual([m['frame'] for m in saved_tl['markers']], [0, 24])
        self.assertIn('clip-edits-1', saved_tl.get('requires', []))


if __name__ == '__main__':
    unittest.main()
