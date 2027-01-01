"""Unit tests for the h3_delivery_queue MCP tool wrapper."""

from __future__ import annotations

import unittest
from typing import Any

from h3c_mcp.context import Target
from h3c_mcp.tools import StudioTools
from h3c_mcp.transport import StudioError


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.long_timeout = 120.0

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
        if path == '/h3c/agent/projects/context':
            return {
                'ok': True,
                'name': 'demo_seq',
                'timeline': '{"boxes":[{"id":"b1","frames":24}]}',
                'settings': {'width': 832, 'height': 480},
                'workflow': {},
                'revision': {'graph': 1, 'timeline': 2},
            }
        if path.startswith('/h3c/timeline/delivery-queue/jobs'):
            if method == 'GET':
                return {'ok': True, 'jobs': [{'id': 'j1', 'sequence': 'demo_seq', 'state': 'queued'}], 'running': False}
            if path.endswith('/cancel'):
                return {'ok': True, 'job': {'id': 'j1', 'state': 'cancelled'}, 'running': False}
            if path.endswith('/retry'):
                return {'ok': True, 'job': {'id': 'j1', 'state': 'queued'}, 'running': bool((body or {}).get('start'))}
            return {'ok': True, 'jobs': [{'id': 'j1', 'sequence': 'demo_seq', 'state': 'queued'}], 'job': {'id': 'j1'}, 'running': False}
        if path == '/h3c/timeline/delivery-queue/start':
            return {'ok': True, 'started': True, 'running': True, 'jobs': []}
        raise AssertionError(f'Unexpected request: {method} {path}')


class DeliveryQueueMcpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeClient()
        self.tools = StudioTools(self.client, None)  # type: ignore[arg-type]
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.rev = {'graph': 1, 'timeline': 2}

    def test_enqueue_single_and_multi_job_routes_and_payload(self) -> None:
        res = self.tools.h3_delivery_queue(
            action='enqueue',
            target=self.target,
            expected_revision=self.rev,
            profile='prores_422_hq_mov',
            loudness_preset='streaming_14',
            in_frame=0,
            out_frame=24,
            auto_start=True,
        )
        self.assertTrue(res['ok'])
        method, path, body = self.client.calls[-1]
        self.assertEqual((method, path), ('POST', '/h3c/timeline/delivery-queue/jobs'))
        self.assertEqual(body['profile'], 'prores_422_hq_mov')
        self.assertEqual(body['loudness_preset'], 'streaming_14')
        self.assertEqual(body['in_frame'], 0)
        self.assertEqual(body['out_frame'], 24)
        self.assertTrue(body['auto_start'])

        self.tools.h3_delivery_queue(
            action='enqueue',
            target=self.target,
            expected_revision=self.rev,
            jobs=[{'profile': 'prores_422_hq_mov'}, {'profile': 'h264_mp4'}],
        )
        _, _, multi_body = self.client.calls[-1]
        self.assertEqual(len(multi_body['jobs']), 2)

    def test_list_start_cancel_retry_do_not_require_target(self) -> None:
        self.tools.h3_delivery_queue(action='list', sequence='demo_seq', state='queued')
        self.assertEqual(
            self.client.calls[-1][:2],
            ('GET', '/h3c/timeline/delivery-queue/jobs?sequence=demo_seq&state=queued'),
        )

        self.tools.h3_delivery_queue(action='start', sequence='demo_seq')
        self.assertEqual(
            self.client.calls[-1],
            ('POST', '/h3c/timeline/delivery-queue/start', {'sequence': 'demo_seq'}),
        )

        self.tools.h3_delivery_queue(action='cancel', job_id='j1')
        self.assertEqual(
            self.client.calls[-1],
            ('POST', '/h3c/timeline/delivery-queue/jobs/j1/cancel', {}),
        )

        self.tools.h3_delivery_queue(action='retry', job_id='j1', auto_start=True)
        self.assertEqual(
            self.client.calls[-1],
            ('POST', '/h3c/timeline/delivery-queue/jobs/j1/retry', {'start': True}),
        )

    def test_validation_errors(self) -> None:
        with self.assertRaises(StudioError) as ctx_enqueue:
            self.tools.h3_delivery_queue(action='enqueue')
        self.assertEqual(ctx_enqueue.exception.code, 'invalid_arguments')

        with self.assertRaises(StudioError) as ctx_cancel:
            self.tools.h3_delivery_queue(action='cancel')
        self.assertEqual(ctx_cancel.exception.code, 'invalid_arguments')

        managed = Target(kind='managed', id='m1')
        with self.assertRaises(StudioError) as ctx_managed:
            self.tools.h3_delivery_queue(action='enqueue', target=managed, expected_revision={'project': 1})
        self.assertEqual(ctx_managed.exception.code, 'unsupported_target_operation')


if __name__ == '__main__':
    unittest.main()
