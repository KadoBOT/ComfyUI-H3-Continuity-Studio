"""Tests for server-side Studio batch runner MCP parity."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import anyio

from tests.support import FixtureStudio
from h3c_mcp.context import JobHandle, Target, VideoSelection
from h3c_mcp.tools import StudioTools
from h3c_mcp.transport import StudioClient, StudioError


def _batch_summary(batch_id='b-123', *, state='running', sequence='native-study', mode='steps', **extra):
    base = dict(
        id=batch_id,
        sequence=sequence,
        project_id='p1',
        title='My Story',
        state=state,
        mode=mode,
        timeline_node='2',
        context_frames=39,
        total_steps=2,
        current_index=0,
        completed_steps=0,
        current_prompt_id='pid-1' if state == 'running' else None,
        current_label='Clip 1',
        pause_requested=False,
        cancel_requested=False,
        pause_reason='',
        request_key=None,
        error=None,
        created=100.0,
        updated=101.0,
        finished=None,
        steps=[],
    )
    base.update(extra)
    return base


class ServerBatchesTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = StudioClient(self.host.url, roots=[Path(self.temp.name)])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, state_dir=Path(self.temp.name))
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.managed_target = Target(kind='managed', id='m-1')
        self.revision = dict(project=1, snapshot=1)
        self.line = dict(
            version=1,
            story=dict(title='My Story'),
            boxes=[
                dict(id='a', frames=22, seed=1, prompt='A'),
                dict(id='b', frames=34, seed=2, prompt='B'),
            ],
        )
        self.api = {
            '2': dict(class_type='H3C_Timeline', inputs=dict(name='native-study', timeline=json.dumps(self.line))),
            '9': dict(class_type='H3C_SaveSegment', inputs={'segment': ['2', 3]}),
        }
        self.context = dict(
            target=self.target.wire(),
            revision=self.revision,
            name='native-study',
            timeline=self.line,
            settings=dict(context_frames=39),
            outputs=['9'],
            workflow=dict(api=self.api, ui={'nodes': []}, timeline_node='2'),
            native_status={
                'boxes': [
                    dict(id='a', status='outdated', index=1),
                    dict(id='b', status='missing', index=2),
                ],
                'bridges': [],
            },
        )
        def context_handler(req):
            body = json.loads(req['body'])
            expected = body.get('expected_revision')
            if expected != self.context['revision']:
                return 409, dict(
                    ok=False,
                    code='revision_conflict',
                    error='Saved native project revision changed; reread before retrying.',
                    current_revision=self.context['revision'],
                )
            return 200, self.context

        self.host.routes[('POST', '/h3c/agent/projects/context')] = context_handler
        self.host.routes[('GET', '/h3c/projects/p1?meta=1')] = lambda _req: (
            200,
            dict(
                ok=True,
                project_id='p1',
                revision=self.context['revision']['project'],
                sequence=self.context['name'],
            ),
        )
        self.host.routes[('GET', '/h3c/projects/p2?meta=1')] = lambda _req: (
            200,
            dict(
                ok=True,
                project_id='p2',
                revision=self.context['revision']['project'],
                sequence=self.context['name'],
            ),
        )
        self.host.routes[('POST', '/h3c/timeline/prepare')] = lambda r: (200, dict(
            ok=True, version=1, timeline=self.line, fingerprint='f' * 64,
            boxes=[dict(id='a', index=1), dict(id='b', index=2)],
            workflow=dict(api=self.api, timeline_node='2'),
        ))
        self.host.routes[('POST', '/h3c/timeline/regeneration')] = (
            200,
            dict(ok=True, needs_rebuild=False, receipt=None),
        )

    def _requests(self, method=None, path=None):
        out = []
        for req in self.host.requests:
            if method and req['method'] != method:
                continue
            if path and req['path'] != path:
                continue
            out.append(req)
        return out

    def test_batch_jobs_list_get_pause_resume_cancel(self):
        listed = dict(
            ok=True,
            batches=[_batch_summary('b-1', state='running')],
            active_batch_id='b-1',
            sequence_prompts=['p-direct'],
        )
        self.host.routes[('GET', '/h3c/timeline/batches')] = (200, dict(ok=True, batches=[], active_batch_id=None))
        self.host.routes[('GET', '/h3c/timeline/batches?sequence=native-study&include_finished=1')] = (200, listed)
        self.host.routes[('GET', '/h3c/timeline/batches/b-1')] = (200, dict(ok=True, batch=_batch_summary('b-1')))
        self.host.routes[('POST', '/h3c/timeline/batches/b-1/pause')] = (
            200,
            dict(ok=True, batch=_batch_summary('b-1', pause_requested=True)),
        )
        self.host.routes[('POST', '/h3c/timeline/batches/b-1/resume')] = (
            200,
            dict(ok=True, batch=_batch_summary('b-1', state='queued')),
        )
        self.host.routes[('POST', '/h3c/timeline/batches/b-1/cancel')] = (
            200,
            dict(ok=True, batch=_batch_summary('b-1', state='cancelled')),
        )

        # No dummy target required for any action.
        res_empty = self.tools.h3_batch_jobs(action='list')
        self.assertEqual(res_empty['batches'], [])

        res_list = self.tools.h3_batch_jobs(action='list', sequence='native-study', include_finished=True)
        self.assertEqual(res_list['active_batch_id'], 'b-1')
        self.assertEqual(res_list['sequence_prompts'], ['p-direct'])

        res_get = self.tools.h3_batch_jobs(action='get', batch_id='b-1')
        self.assertEqual(res_get['batch']['id'], 'b-1')

        res_pause = self.tools.h3_batch_jobs(action='pause', batch_id='b-1', immediate=True)
        self.assertTrue(res_pause['batch']['pause_requested'])
        pause_req = self._requests('POST', '/h3c/timeline/batches/b-1/pause')[-1]
        self.assertEqual(json.loads(pause_req['body']), {'immediate': True})

        res_resume = self.tools.h3_batch_jobs(action='resume', batch_id='b-1')
        self.assertEqual(res_resume['batch']['state'], 'queued')
        resume_reqs = self._requests('POST', '/h3c/timeline/batches/b-1/resume')
        self.assertEqual(len(resume_reqs), 1)
        self.assertEqual(json.loads(resume_reqs[-1]['body']), {})

        res_skip = self.tools.h3_batch_jobs(action='resume', batch_id='b-1', skip_failed=True)
        self.assertEqual(res_skip['batch']['state'], 'queued')
        resume_reqs = self._requests('POST', '/h3c/timeline/batches/b-1/resume')
        self.assertEqual(len(resume_reqs), 2)
        self.assertEqual(json.loads(resume_reqs[-1]['body']), {'skip_failed': True})

        res_cancel = self.tools.h3_batch_jobs(action='cancel', batch_id='b-1')
        self.assertEqual(res_cancel['batch']['state'], 'cancelled')
        self.assertEqual(len(self._requests('POST', '/h3c/timeline/batches/b-1/cancel')), 1)

        for action in ('get', 'pause', 'resume', 'cancel'):
            with self.subTest(missing_batch_id=action):
                with self.assertRaises(StudioError) as ctx:
                    self.tools.h3_batch_jobs(action=action)
                self.assertEqual(ctx.exception.code, 'invalid_arguments')

    def test_job_status_cancel_resume_handle_batch_directly_without_receipt(self):
        handle = JobHandle(kind='batch', id='b-123')
        polls = [
            _batch_summary('b-123', state='running'),
            _batch_summary('b-123', state='paused', pause_reason='user_paused'),
            _batch_summary('b-123', state='succeeded'),
        ]
        poll_idx = {'n': 0}

        def get_batch(_req):
            idx = min(poll_idx['n'], len(polls) - 1)
            poll_idx['n'] += 1
            return 200, dict(ok=True, batch=polls[idx])

        self.host.routes[('GET', '/h3c/timeline/batches/b-123')] = get_batch
        self.host.routes[('POST', '/h3c/timeline/batches/b-123/cancel')] = (
            200,
            dict(ok=True, batch=_batch_summary('b-123', state='cancelled')),
        )
        self.host.routes[('POST', '/h3c/timeline/batches/b-123/resume')] = (
            200,
            dict(ok=True, batch=_batch_summary('b-123', state='queued')),
        )

        # wait_seconds stops immediately once state == 'paused' (never polls the 3rd state).
        started = time.monotonic()
        status = anyio.run(lambda: self.tools.h3_job_status(handle, wait_seconds=10))
        elapsed = time.monotonic() - started
        self.assertEqual(status['state'], 'paused')
        self.assertEqual(status['job'], {'kind': 'batch', 'id': 'b-123'})
        self.assertEqual(status['data']['pause_reason'], 'user_paused')
        self.assertEqual(poll_idx['n'], 2)
        self.assertLess(elapsed, 5.0)

        cancelled = self.tools.h3_cancel_job(handle)
        self.assertEqual(cancelled['batch']['state'], 'cancelled')
        self.assertEqual(len(self._requests('POST', '/h3c/timeline/batches/b-123/cancel')), 1)

        resumed = self.tools.h3_resume_job(handle)
        self.assertEqual(resumed['batch']['state'], 'queued')
        self.assertEqual(len(self._requests('POST', '/h3c/timeline/batches/b-123/resume')), 1)

    def test_plan_and_render_video_server_batch_forwards_request_key_and_handles_replay(self):
        step_a = dict(kind='box', id='a', number=1, role='forced_outdated', reason='Resolution changed', unfreeze_ending=True, defer_full_video=True)
        step_b = dict(kind='box', id='b', number=2, role='unrendered', reason='', unfreeze_ending=False, defer_full_video=False)
        step_replace = dict(kind='bridge', id='b', number=2, mode='replace', role='unrendered', defer_full_video=False)
        batch_plan_calls = []

        def bp_handler(req):
            body = json.loads(req['body'])
            batch_plan_calls.append(body)
            selected = body.get('selected_outdated')
            if selected == []:
                return 200, dict(
                    ok=True,
                    outdated_items=[dict(key='box:a', kind='box', id='a', number=1, label='Clip 1', reason='Resolution changed', deferred=False)],
                    steps=[step_a, step_b, step_replace],
                    affected_replacements=[],
                    skip_outdated_blocked=dict(blocked=False, blockers=[]),
                )
            return 200, dict(
                ok=True,
                outdated_items=[dict(key='box:a', kind='box', id='a', number=1, label='Clip 1', reason='Resolution changed', deferred=False)],
                steps=[step_a, step_b, step_replace],
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            )

        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = bp_handler

        created_batches = {}
        create_calls = []

        def create_handler(req):
            body = json.loads(req['body'])
            create_calls.append((dict(req['headers']), body))
            key = body.get('request_key') or req['headers'].get('Idempotency-Key')
            if key in created_batches:
                return 200, dict(ok=True, batch=created_batches[key])
            batch = _batch_summary(
                f'batch-{len(created_batches) + 1}',
                state='running',
                mode=body['mode'],
                total_steps=len(body['steps']),
                request_key=key,
                steps=body['steps'],
            )
            created_batches[key] = batch
            return 201, dict(ok=True, batch=batch)

        self.host.routes[('POST', '/h3c/timeline/batches')] = create_handler
        self.host.routes[('GET', '/h3c/timeline/batches?include_finished=1')] = lambda _req: (
            200,
            dict(ok=True, batches=list(created_batches.values()), active_batch_id=None),
        )

        # Reject managed target, takes_count=2, and non-'all' selection.
        for label, call in (
            ('managed', lambda: self.tools.h3_render_video(
                self.managed_target, {'project': 1}, 'rk-m', 'sha', VideoSelection(kind='all'), server_batch=True,
            )),
            ('managed_plan', lambda: self.tools.h3_plan_video(
                self.managed_target, {'project': 1}, VideoSelection(kind='all'), server_batch=True,
            )),
            ('takes_count', lambda: self.tools.h3_render_video(
                self.target, self.revision, 'rk-t', 'sha', VideoSelection(kind='all'), takes_count=2, server_batch=True,
            )),
            ('boxes', lambda: self.tools.h3_render_video(
                self.target, self.revision, 'rk-b', 'sha', VideoSelection(kind='boxes', ids=['a']), server_batch=True,
            )),
            ('boxes_plan', lambda: self.tools.h3_plan_video(
                self.target, self.revision, VideoSelection(kind='boxes', ids=['a']), server_batch=True,
            )),
        ):
            with self.subTest(reject=label):
                with self.assertRaises(StudioError) as ctx:
                    call()
                self.assertEqual(ctx.exception.code, 'unsupported_target_operation')

        # 1. Plan with server_batch=True, include_outdated=False calls /h3c/timeline/batch-plan
        #    and includes only unrendered steps (excluding forced_outdated and legacy replace).
        sel_unrendered = VideoSelection(kind='all', include_outdated=False)
        plan_unrendered = self.tools.h3_plan_video(self.target, self.revision, sel_unrendered, server_batch=True)
        self.assertEqual(batch_plan_calls[-1].get('selected_outdated'), [])
        self.assertIn('batch_plan', plan_unrendered['plan'])
        self.assertEqual(plan_unrendered['plan']['batch_plan']['steps'], [step_b])
        self.assertEqual(plan_unrendered['plan']['batch_plan']['total_steps'], 1)
        self.assertEqual(plan_unrendered['plan']['unit'], {'kind': 'box', 'id': 'b', 'index': 2})

        # Confirm plan_sha256 incorporates batch_plan.
        plan_non_batch = self.tools.h3_plan_video(self.target, self.revision, sel_unrendered, server_batch=False)
        self.assertNotIn('batch_plan', plan_non_batch['plan'])
        self.assertNotEqual(plan_unrendered['plan_sha256'], plan_non_batch['plan_sha256'])

        # 2. Submit 1-step unrendered plan -> mode='unrendered' with 1 'next' slot, request_key forwarded.
        res1 = self.tools.h3_render_video(
            self.target, self.revision, 'rk-unrendered-1', plan_unrendered['plan_sha256'], sel_unrendered,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(res1['job'], {'kind': 'batch', 'id': 'batch-1', 'target': self.target.wire(), 'request_key': 'rk-unrendered-1'})
        headers1, body1 = create_calls[-1]
        self.assertEqual(body1['mode'], 'unrendered')
        self.assertEqual(body1['steps'], [{'kind': 'next', 'label': 'Run 1', 'defer_full_video': False}])
        self.assertEqual(body1['request_key'], 'rk-unrendered-1')
        self.assertEqual(headers1.get('Idempotency-Key'), 'rk-unrendered-1')
        self.assertEqual(body1['sequence'], 'native-study')
        self.assertEqual(body1['project_id'], 'p1')
        self.assertEqual(body1['title'], 'My Story')
        self.assertEqual(body1['timeline_node'], '2')
        self.assertEqual(body1['context_frames'], 39)
        self.assertEqual(body1['outputs'], ['9'])
        self.assertIsInstance(body1['prompt']['2']['inputs']['timeline'], str)
        self.assertNotIn('render_box', body1['base_timeline'])
        self.assertNotIn('render_box', json.loads(body1['prompt']['2']['inputs']['timeline']))

        # Warm ReceiptStore replay with identical request_key short-circuits cleanly without extra POST.
        res1_replay = self.tools.h3_render_video(
            self.target, self.revision, 'rk-unrendered-1', plan_unrendered['plan_sha256'], sel_unrendered,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(res1_replay['job']['id'], 'batch-1')
        self.assertEqual(len(create_calls), 1)

        # 3. Submit include_outdated=True -> mode='steps' with canonical filtered steps.
        sel_steps = VideoSelection(kind='all', include_outdated=True)
        plan_steps = self.tools.h3_plan_video(self.target, self.revision, sel_steps, server_batch=True)
        self.assertEqual(plan_steps['plan']['batch_plan']['total_steps'], 2)
        res2 = self.tools.h3_render_video(
            self.target, self.revision, 'rk-steps-1', plan_steps['plan_sha256'], sel_steps,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(res2['job']['id'], 'batch-2')
        headers2, body2 = create_calls[-1]
        self.assertEqual(body2['mode'], 'steps')
        self.assertEqual(body2['steps'], [step_a, step_b])
        self.assertEqual(body2['request_key'], 'rk-steps-1')
        self.assertEqual(headers2.get('Idempotency-Key'), 'rk-steps-1')

        # 4. Reject server_batch=True, include_outdated=False when skip_outdated_blocked.blocked is True.
        blocker = dict(
            id='a', number=1, caused_by_id='b', caused_by_number=2,
            reason='Resolution changed',
            message='Clip 2 requires Clip 1 to re-render first (Resolution changed)',
        )
        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = (
            200,
            dict(
                ok=True,
                outdated_items=[dict(key='box:a', kind='box', id='a', number=1, label='Clip 1', reason='Resolution changed', deferred=False)],
                steps=[step_a, step_b],
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=True, blockers=[blocker]),
            ),
        )
        blocked_plan = self.tools.h3_plan_video(self.target, self.revision, sel_unrendered, server_batch=True)
        self.assertTrue(blocked_plan['plan']['blocked'])
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_render_video(
                self.target, self.revision, 'rk-blocked', blocked_plan['plan_sha256'], sel_unrendered,
                takes_count=1, server_batch=True,
            )
        self.assertIn('Clip 2 requires Clip 1', str(ctx.exception))
        self.assertEqual(len(create_calls), 2)

        # 5. Direct /prompt is never called for server_batch=True.
        self.assertEqual(self._requests('POST', '/prompt'), [])

    def test_server_batch_replay_after_step_advances_and_dropped_ack_preserves_idempotency_conflict(self):
        step_a = dict(kind='box', id='a', number=1, role='unrendered', reason='', unfreeze_ending=False, defer_full_video=True)
        step_b = dict(kind='box', id='b', number=2, role='unrendered', reason='', unfreeze_ending=False, defer_full_video=False)
        bp_state = {'steps': [step_a, step_b]}
        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = lambda _req: (
            200,
            dict(
                ok=True,
                outdated_items=[],
                steps=list(bp_state['steps']),
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            ),
        )
        created_batches = {}
        drop_next = {'flag': True}
        create_calls = []

        def create_handler(req):
            body = json.loads(req['body'])
            create_calls.append(body)
            key = body.get('request_key') or req['headers'].get('Idempotency-Key')
            if key in created_batches:
                return 200, dict(ok=True, batch=created_batches[key])
            batch = _batch_summary(
                f'batch-replay-{len(created_batches) + 1}',
                state='running',
                sequence=body['sequence'],
                mode=body['mode'],
                total_steps=len(body['steps']),
                current_index=0,
                completed_steps=0,
                request_key=key,
                steps=body['steps'],
            )
            created_batches[key] = batch
            if drop_next['flag']:
                drop_next['flag'] = False
                return None  # simulate dropped 201 ack after server persisted batch
            return 201, dict(ok=True, batch=batch)

        self.host.routes[('POST', '/h3c/timeline/batches')] = create_handler
        self.host.routes[('GET', '/h3c/timeline/batches?include_finished=1')] = lambda _req: (
            200,
            dict(ok=True, batches=list(created_batches.values()), active_batch_id=None),
        )

        sel_unrendered = VideoSelection(kind='all', include_outdated=False)
        plan = self.tools.h3_plan_video(self.target, self.revision, sel_unrendered, server_batch=True)

        # First call succeeds on the server, then drops the 201 acknowledgement mid-flight.
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_render_video(
                self.target, self.revision, 'rk-drop-1', plan['plan_sha256'], sel_unrendered,
                takes_count=1, server_batch=True,
            )
        self.assertEqual(ctx.exception.code, 'connection_error')
        self.assertEqual(len(create_calls), 1)

        # Step 1 advances on disk -> batch-plan mutates and then becomes completely empty.
        created_batches['rk-drop-1']['completed_steps'] = 2
        created_batches['rk-drop-1']['current_index'] = 2
        created_batches['rk-drop-1']['state'] = 'succeeded'
        self.context['revision'] = {'project': 2, 'snapshot': 1}
        bp_state['steps'] = []

        # Retry on fresh/empty ReceiptStore (adapter restart after dropped ack + finished batch
        # + bumped project revision) succeeds without revision_conflict.
        with tempfile.TemporaryDirectory() as restart_dir:
            restarted_tools = StudioTools(self.client, None, state_dir=Path(restart_dir))
            replayed_restart = restarted_tools.h3_render_video(
                self.target, self.revision, 'rk-drop-1', plan['plan_sha256'], sel_unrendered,
                takes_count=1, server_batch=True,
            )
            self.assertEqual(replayed_restart['job']['id'], 'batch-replay-1')
            self.assertEqual(replayed_restart['state'], 'succeeded')
            self.assertEqual(len(create_calls), 1)

            # Reusing the same request_key with a different mode or sequence raises idempotency_conflict.
            with self.assertRaises(StudioError) as ctx:
                restarted_tools.h3_render_video(
                    self.target, self.revision, 'rk-drop-1', plan['plan_sha256'],
                    VideoSelection(kind='all', include_outdated=True),
                    takes_count=1, server_batch=True,
                )
            self.assertEqual(ctx.exception.code, 'idempotency_conflict')

            prev_name = self.context['name']
            self.context['name'] = 'other-sequence'
            try:
                with tempfile.TemporaryDirectory() as seq_dir:
                    seq_tools = StudioTools(self.client, None, state_dir=Path(seq_dir))
                    with self.assertRaises(StudioError) as ctx:
                        seq_tools.h3_render_video(
                            self.target, self.revision, 'rk-drop-1', plan['plan_sha256'], sel_unrendered,
                            takes_count=1, server_batch=True,
                        )
                    self.assertEqual(ctx.exception.code, 'idempotency_conflict')
            finally:
                self.context['name'] = prev_name

        # Retry on the original warm ReceiptStore after batch-plan becomes empty also succeeds
        # and still rejects a mismatched plan_sha256 with idempotency_conflict.
        replayed_warm = self.tools.h3_render_video(
            self.target, self.revision, 'rk-drop-1', plan['plan_sha256'], sel_unrendered,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(replayed_warm['job']['id'], 'batch-replay-1')

        # Also test warm ReceiptStore directly from a normal 201 create -> mutate batch-plan -> replay + conflict.
        bp_state['steps'] = [step_a]
        plan2 = self.tools.h3_plan_video(self.target, self.context['revision'], sel_unrendered, server_batch=True)
        created2 = self.tools.h3_render_video(
            self.target, self.context['revision'], 'rk-warm-2', plan2['plan_sha256'], sel_unrendered,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(created2['job']['id'], 'batch-replay-2')
        bp_state['steps'] = []
        warm_replay = self.tools.h3_render_video(
            self.target, self.context['revision'], 'rk-warm-2', plan2['plan_sha256'], sel_unrendered,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(warm_replay['job']['id'], created2['job']['id'])
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_render_video(
                self.target, self.context['revision'], 'rk-warm-2', 'f' * 64, sel_unrendered,
                takes_count=1, server_batch=True,
            )
        self.assertEqual(ctx.exception.code, 'idempotency_conflict')

        # Direct HTTP 200 race replay from POST /h3c/timeline/batches also succeeds cleanly.
        bp_state['steps'] = [step_a]
        plan3 = self.tools.h3_plan_video(self.target, self.context['revision'], sel_unrendered, server_batch=True)
        self.host.routes[('GET', '/h3c/timeline/batches?include_finished=1')] = (
            200,
            dict(ok=True, batches=[], active_batch_id=None),
        )
        created_batches['rk-race-3'] = _batch_summary(
            'batch-race-3',
            state='running',
            sequence='native-study',
            mode='unrendered',
            total_steps=1,
            request_key='rk-race-3',
        )
        race_res = self.tools.h3_render_video(
            self.target, self.context['revision'], 'rk-race-3', plan3['plan_sha256'], sel_unrendered,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(race_res['job']['id'], 'batch-race-3')

    def test_server_batch_empty_store_replay_survives_step0_writeback_revision_and_seed_mutation(self):
        step_a = dict(kind='box', id='a', number=1, role='unrendered', reason='', unfreeze_ending=False, defer_full_video=True)
        step_b = dict(kind='box', id='b', number=2, role='unrendered', reason='', unfreeze_ending=False, defer_full_video=False)
        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = (
            200,
            dict(
                ok=True,
                outdated_items=[],
                steps=[step_a, step_b],
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            ),
        )
        created_batches = {}
        create_calls = []

        def create_handler(req):
            body = json.loads(req['body'])
            create_calls.append(body)
            key = (body.get('request_key') or req['headers'].get('Idempotency-Key') or '').strip()
            batch = _batch_summary(
                'batch-step0-wb',
                state='running',
                sequence=body['sequence'],
                mode=body['mode'],
                total_steps=len(body['steps']),
                current_index=0,
                completed_steps=0,
                request_key=key,
                steps=body['steps'],
            )
            created_batches[key] = batch
            # Simulate synchronous Step 0 merge_step_mutation_to_project:
            # bumps revision['project'] AND mutates box seed on disk while still on Step 0.
            self.context['revision'] = {'project': 2, 'snapshot': 1}
            self.line['boxes'][0]['seed'] = 99999
            return None  # drop 201 ack after server persisted batch and ran Step 0 tick

        self.host.routes[('POST', '/h3c/timeline/batches')] = create_handler
        self.host.routes[('GET', '/h3c/timeline/batches?include_finished=1')] = lambda _req: (
            200,
            dict(ok=True, batches=list(created_batches.values()), active_batch_id='batch-step0-wb'),
        )

        orig_rev = {'project': 1, 'snapshot': 1}
        sel_unrendered = VideoSelection(kind='all', include_outdated=False)
        plan = self.tools.h3_plan_video(self.target, orig_rev, sel_unrendered, server_batch=True)

        # First call runs Step 0 write-back on server, then drops the 201 ack.
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_render_video(
                self.target, orig_rev, '  rk-step0-wb  ', plan['plan_sha256'], sel_unrendered,
                takes_count=1, server_batch=True,
            )
        self.assertEqual(ctx.exception.code, 'connection_error')
        self.assertEqual(self.context['revision'], {'project': 2, 'snapshot': 1})
        self.assertEqual(self.line['boxes'][0]['seed'], 99999)
        self.assertEqual(len(create_calls), 1)

        # Retry with a fresh/empty ReceiptStore using original revision and original plan_sha256
        # must succeed without revision_conflict or false idempotency_conflict.
        with tempfile.TemporaryDirectory() as fresh_dir:
            fresh_tools = StudioTools(self.client, None, state_dir=Path(fresh_dir))
            replayed = fresh_tools.h3_render_video(
                self.target, orig_rev, 'rk-step0-wb', plan['plan_sha256'], sel_unrendered,
                takes_count=1, server_batch=True,
            )
            self.assertEqual(replayed['job']['id'], 'batch-step0-wb')
            self.assertEqual(replayed['state'], 'running')
            self.assertEqual(len(create_calls), 1)

            # Warm ReceiptStore mismatch on plan_sha256 still raises idempotency_conflict.
            with self.assertRaises(StudioError) as ctx:
                fresh_tools.h3_render_video(
                    self.target, orig_rev, 'rk-step0-wb', '1' * 64, sel_unrendered,
                    takes_count=1, server_batch=True,
                )
            self.assertEqual(ctx.exception.code, 'idempotency_conflict')

        # Mismatched mode, project_id, timeline_node, or sequence on empty ReceiptStore raises idempotency_conflict.
        for label, bad_target, bad_sel, bad_seq in (
            ('mode', self.target, VideoSelection(kind='all', include_outdated=True), 'native-study'),
            ('project_id', Target(kind='native', project_id='p2', timeline_node='2'), sel_unrendered, 'native-study'),
            ('timeline_node', Target(kind='native', project_id='p1', timeline_node='99'), sel_unrendered, 'native-study'),
            ('sequence', self.target, sel_unrendered, 'different-sequence'),
        ):
            with self.subTest(mismatch=label):
                prev_seq = self.context['name']
                self.context['name'] = bad_seq
                try:
                    with tempfile.TemporaryDirectory() as mismatch_dir:
                        mismatch_tools = StudioTools(self.client, None, state_dir=Path(mismatch_dir))
                        with self.assertRaises(StudioError) as ctx:
                            mismatch_tools.h3_render_video(
                                bad_target, orig_rev, 'rk-step0-wb', plan['plan_sha256'], bad_sel,
                                takes_count=1, server_batch=True,
                            )
                        self.assertEqual(ctx.exception.code, 'idempotency_conflict')
                finally:
                    self.context['name'] = prev_seq

    def test_render_video_server_batch_forwards_none_for_linked_context_frames_and_preserves_zero(self):
        step_a = dict(kind='box', id='a', number=1, role='unrendered', reason='', unfreeze_ending=False, defer_full_video=False)
        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = lambda _req: (
            200,
            dict(
                ok=True,
                outdated_items=[],
                steps=[step_a],
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            ),
        )
        create_calls = []

        def create_handler(req):
            body = json.loads(req['body'])
            create_calls.append(body)
            return 201, dict(
                ok=True,
                batch=_batch_summary(
                    f'batch-ctx-{len(create_calls)}',
                    state='running',
                    sequence=body['sequence'],
                    mode=body['mode'],
                    total_steps=len(body['steps']),
                    steps=body['steps'],
                ),
            )

        self.host.routes[('POST', '/h3c/timeline/batches')] = create_handler
        self.host.routes[('GET', '/h3c/timeline/batches?include_finished=1')] = (
            200,
            dict(ok=True, batches=[], active_batch_id=None),
        )

        # Linked context_frames -> context['settings']['context_frames'] is None -> forward None (never 39).
        self.context['settings'] = {'context_frames': None}
        self.api['2']['inputs']['context_frames'] = ['10', 0]
        self.api['10'] = dict(class_type='PrimitiveInt', inputs={'value': 24})
        sel = VideoSelection(kind='all', include_outdated=False)
        plan_linked = self.tools.h3_plan_video(self.target, self.revision, sel, server_batch=True)
        self.tools.h3_render_video(
            self.target, self.revision, 'rk-ctx-linked', plan_linked['plan_sha256'], sel,
            takes_count=1, server_batch=True,
        )
        self.assertIn('context_frames', create_calls[-1])
        self.assertIsNone(create_calls[-1]['context_frames'])

        # Literal context_frames=0 -> forward 0 (never 39).
        self.context['settings'] = {'context_frames': 0}
        self.api['2']['inputs']['context_frames'] = 0
        self.api.pop('10', None)
        plan_zero = self.tools.h3_plan_video(self.target, self.revision, sel, server_batch=True)
        self.tools.h3_render_video(
            self.target, self.revision, 'rk-ctx-zero', plan_zero['plan_sha256'], sel,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(create_calls[-1]['context_frames'], 0)

    def test_server_batch_rerender_all_with_keep_seeds_and_managed_rejection(self):
        with self.assertRaises(StudioError) as ctx:
            VideoSelection(kind='all', keep_seeds=True).wire_managed()
        self.assertEqual(ctx.exception.code, 'unsupported_target_operation')

        step_a = dict(kind='box', id='a', number=1, role='rerender', reason='', unfreeze_ending=True, defer_full_video=True)
        step_b = dict(kind='box', id='b', number=2, role='rerender', reason='', unfreeze_ending=False, defer_full_video=False)
        bp_bodies = []

        def bp_handler(req):
            body = json.loads(req['body'])
            bp_bodies.append(body)
            return 200, dict(
                ok=True,
                outdated_items=[],
                rendered_items=[
                    dict(key='box:a', kind='box', id='a', number=1, label='Clip 1', reason='', deferred=False),
                    dict(key='box:b', kind='box', id='b', number=2, label='Clip 2', reason='', deferred=False),
                ],
                steps=[step_a, step_b],
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            )

        create_bodies = []

        def create_handler(req):
            body = json.loads(req['body'])
            create_bodies.append(body)
            return 201, dict(
                ok=True,
                batch=_batch_summary(
                    'batch-rerender-all',
                    state='running',
                    sequence=body['sequence'],
                    mode=body['mode'],
                    total_steps=len(body['steps']),
                    steps=body['steps'],
                ),
            )

        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = bp_handler
        self.host.routes[('POST', '/h3c/timeline/batches')] = create_handler
        self.host.routes[('GET', '/h3c/timeline/batches?include_finished=1')] = (
            200,
            dict(ok=True, batches=[], active_batch_id=None),
        )

        sel = VideoSelection(kind='all', rerender=True, keep_seeds=True)
        plan = self.tools.h3_plan_video(self.target, self.revision, sel, server_batch=True)
        self.assertEqual(bp_bodies[-1].get('include_all'), True)
        self.assertEqual(plan['plan']['batch_plan']['rendered_count'], 2)
        self.assertEqual(plan['plan']['batch_plan']['total_steps'], 2)
        self.assertTrue(all(step.get('keep_seed') is True for step in plan['plan']['batch_plan']['steps']))

        res = self.tools.h3_render_video(
            self.target, self.revision, 'rk-rerender-all', plan['plan_sha256'], sel,
            takes_count=1, server_batch=True,
        )
        self.assertEqual(res['job']['id'], 'batch-rerender-all')
        self.assertEqual(create_bodies[-1]['mode'], 'steps')
        self.assertEqual(create_bodies[-1].get('keep_seeds'), True)
        self.assertTrue(all(step.get('keep_seed') is True for step in create_bodies[-1]['steps']))


if __name__ == '__main__':
    unittest.main()
