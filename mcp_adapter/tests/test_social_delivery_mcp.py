"""Unit tests for social delivery presets and per-clip reframe_box in MCP tools."""

from __future__ import annotations

import json
import unittest
from typing import Any

from h3c_mcp.context import Target
from h3c_mcp.tools import StudioTools
from h3c_mcp.tools.timeline import TimelineOperation
from h3c_mcp.transport import StudioError


class _FakeSocialClient:
    def __init__(self, doc: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.long_timeout = 120.0
        self.doc: dict[str, Any] = doc or {
            'timeline': {
                'boxes': [{'id': 'b1', 'prompt': 'wide sunset', 'frames': 85, 'seed': 123}],
            },
        }
        self.revision = {'graph': 1, 'timeline': 2}

    def json(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        method: str = 'GET',
        key: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, path, body))
        if path == '/h3c/agent/projects/read':
            return {
                'ok': True,
                'name': 'demo_seq',
                'document_json': json.dumps(self.doc),
                'settings': {'width': 832, 'height': 480},
                'revision': dict(self.revision),
            }
        if path == '/h3c/agent/projects/save':
            assert body is not None
            self.doc = body['document']
            self.revision = {'graph': 1, 'timeline': self.revision['timeline'] + 1}
            return {'ok': True, 'revision': dict(self.revision)}
        if path == '/h3c/agent/projects/context':
            return {
                'ok': True,
                'name': 'demo_seq',
                'timeline': json.dumps(self.doc),
                'settings': {'width': 832, 'height': 480},
                'workflow': {},
                'revision': dict(self.revision),
            }
        if path == '/h3c/timeline/video/build':
            return {'ok': True, 'delivery_video': {'building': False, 'file': {'filename': 'out.mp4'}}}
        if path == '/h3c/timeline/delivery-queue/jobs':
            return {'ok': True, 'jobs': [{'id': 'j1', 'state': 'queued'}], 'job': {'id': 'j1'}, 'running': False}
        raise AssertionError(f'Unexpected request: {method} {path}')


class SocialDeliveryMcpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeSocialClient()
        self.tools = StudioTools(self.client, None)  # type: ignore[arg-type]
        self.target = Target(kind='native', project_id='p1', timeline_node='2')

    def test_reframe_box_sets_clears_and_validates_crop_x(self) -> None:
        # 1. Set crop_x=-0.45 -> persisted and adds clip-edits-1
        res = self.tools.h3_timeline_edit(
            target=self.target,
            expected_revision=self.client.revision,
            operations=[TimelineOperation(op='reframe_box', box_id='b1', crop_x=-0.45)],
        )
        self.assertTrue(res['ok'])
        tl = self.client.doc['timeline']
        self.assertAlmostEqual(tl['boxes'][0]['crop_x'], -0.45)
        self.assertIn('clip-edits-1', tl.get('requires', []))

        # 2. Reset via crop_x=0.0 -> omits crop_x and prunes clip-edits-1
        res2 = self.tools.h3_timeline_edit(
            target=self.target,
            expected_revision=self.client.revision,
            operations=[TimelineOperation(op='reframe_box', box_id='b1', crop_x=0.0)],
        )
        self.assertTrue(res2['ok'])
        tl2 = self.client.doc['timeline']
        self.assertNotIn('crop_x', tl2['boxes'][0])
        self.assertNotIn('clip-edits-1', tl2.get('requires', []))

        # 3. Omitting crop_x defaults to 0.0 and clears an existing crop_x
        res_set = self.tools.h3_timeline_edit(
            target=self.target,
            expected_revision=self.client.revision,
            operations=[TimelineOperation(op='reframe_box', box_id='b1', crop_x=0.6)],
        )
        self.assertTrue(res_set['ok'])
        self.assertAlmostEqual(self.client.doc['timeline']['boxes'][0]['crop_x'], 0.6)

        res_clear = self.tools.h3_timeline_edit(
            target=self.target,
            expected_revision=self.client.revision,
            operations=[TimelineOperation(op='reframe_box', box_id='b1')],
        )
        self.assertTrue(res_clear['ok'])
        tl3 = self.client.doc['timeline']
        self.assertNotIn('crop_x', tl3['boxes'][0])
        self.assertNotIn('clip-edits-1', tl3.get('requires', []))

        # 4. Reject out-of-range crop_x
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_timeline_edit(
                target=self.target,
                expected_revision=self.client.revision,
                operations=[TimelineOperation(op='reframe_box', box_id='b1', crop_x=1.5)],
            )
        self.assertEqual(ctx.exception.code, 'invalid_arguments')

    def test_build_video_and_delivery_queue_forward_social_params(self) -> None:
        res_build = self.tools.h3_timeline_build_video(
            target=self.target,
            expected_revision=self.client.revision,
            quality='master',
            aspect_preset='vertical_9_16',
            framing_mode='fit_blur_bg',
        )
        self.assertTrue(res_build['ok'])
        method, path, body = self.client.calls[-1]
        self.assertEqual((method, path), ('POST', '/h3c/timeline/video/build'))
        self.assertEqual(body['aspect_preset'], 'vertical_9_16')
        self.assertEqual(body['framing_mode'], 'fit_blur_bg')

        res_queue = self.tools.h3_delivery_queue(
            action='enqueue',
            target=self.target,
            expected_revision=self.client.revision,
            aspect_preset='portrait_4_5',
            framing_mode='fit_letterbox',
        )
        self.assertTrue(res_queue['ok'])
        q_method, q_path, q_body = self.client.calls[-1]
        self.assertEqual((q_method, q_path), ('POST', '/h3c/timeline/delivery-queue/jobs'))
        self.assertEqual(q_body['aspect_preset'], 'portrait_4_5')
        self.assertEqual(q_body['framing_mode'], 'fit_letterbox')


if __name__ == '__main__':
    unittest.main()
