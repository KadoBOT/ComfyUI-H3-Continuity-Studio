import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import anyio

from tests.support import FixtureStudio
from h3c_mcp import jobs as jobs_module
from h3c_mcp.context import VideoSelection
from h3c_mcp.jobs import NativeJobs
from h3c_mcp.tools import JobHandle, StudioTools, Target
from h3c_mcp.transport import StudioClient, StudioError


class NativeJobsTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = StudioClient(self.host.url, roots=[Path(self.temp.name)])
        self.addCleanup(self.client.close)
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.revision = dict(project=1, snapshot=1)
        self.line = dict(
            version=1,
            boxes=[dict(
                id='a', frames=22, seed=1, prompt='A',
                layers=[dict(id='layer-b', seed=2, prompt='Alt')],
                patches=[dict(id='patch-1', kind='ai_chunk', in_frame=0, out_frame=17)],
            )],
        )
        self.api = {'2': dict(class_type='H3C_Timeline', inputs=dict(name='native-study', timeline=json.dumps(self.line))),
                    '9': dict(class_type='H3C_SaveSegment', inputs={'segment': ['2', 3]})}
        self.context = dict(
            target=self.target.wire(), revision=self.revision, name='native-study', timeline=self.line,
            settings={}, outputs=['9'], workflow=dict(api=self.api, ui={'nodes': []}, timeline_node='2'),
            native_status={'boxes': [dict(id='a', status='missing', index=1)], 'bridges': []},
        )
        self.host.routes[('POST', '/h3c/agent/projects/context')] = lambda r: (200, self.context)
        self.host.routes[('POST', '/h3c/timeline/prepare')] = lambda r: (200, dict(
            ok=True, version=1, timeline=self.line, fingerprint='f' * 64,
            boxes=[dict(id='a', index=1)], workflow=dict(api=self.api, timeline_node='2'),
        ))
        self.host.routes[('POST', '/h3c/timeline/regeneration')] = (200, dict(ok=True, needs_rebuild=False, receipt=None))
        self.queue = {'queue_running': [], 'queue_pending': []}
        self.history = {}
        self.host.routes[('GET', '/queue')] = lambda request: (200, self.queue)
        self.host.routes[('POST', '/prompt')] = self.accept
        self.jobs = NativeJobs(self.client, Path(self.temp.name))

    def accept(self, request):
        body = json.loads(request['body'])
        self.submitted = body
        self.queue['queue_pending'].append([1, body['prompt_id'], body['prompt'], body['extra_data'], body['partial_execution_targets']])
        self.host.routes[('GET', '/history/' + body['prompt_id'])] = lambda req: (200, self.history)
        return 200, {'prompt_id': body['prompt_id']}

    def plan(self, selection=None):
        return self.jobs.prepare(self.target, self.revision, selection or {'kind': 'all'})

    def render(self, key='one-render', selection=None, takes_count=1):
        sel = selection or {'kind': 'all'}
        plan = self.plan(sel)
        return self.jobs.submit_video(self.target, self.revision, sel, plan['plan_sha256'], key, takes_count=takes_count)

    def posts(self):
        return [r for r in self.host.requests if r['method'] == 'POST' and r['path'] == '/prompt']

    def test_planning_is_read_only_and_submission_is_one_unit(self):
        planned = self.plan()
        self.assertIn('plan', planned)
        self.assertEqual(planned['plan']['unit']['id'], 'a')
        self.assertEqual(self.posts(), [])
        result = self.render()
        self.assertEqual(len(self.posts()), 1)
        line = json.loads(self.submitted['prompt']['2']['inputs']['timeline'])
        self.assertEqual(line['render_box'], 1)
        self.assertEqual(self.jobs.status(JobHandle.model_validate(result['job']))['state'], 'queued')
        self.assertEqual(len(self.posts()), 1)

    def test_layers_patches_flatten_and_defer_full_video_selections(self):
        for kind, target_id, tl_key in (
            ('layers', 'layer-b', 'render_layer'),
            ('patches', 'patch-1', 'render_patch'),
            ('flatten', 'a', 'render_flatten'),
        ):
            with self.subTest(kind=kind):
                sel = {'kind': kind, 'ids': [target_id], 'defer_full_video': True}
                res = self.render(key=f'key-{kind}', selection=sel)
                self.assertEqual(res['state'], 'accepted')
                tl = json.loads(self.submitted['prompt']['2']['inputs']['timeline'])
                self.assertEqual(tl[tl_key], target_id)
                self.assertTrue(tl['defer_full_video'])
                self.assertNotIn('render_box', tl)

    def test_takes_count_submits_idempotent_multi_take_jobs(self):
        res = self.render(key='multi-take', takes_count=3)
        self.assertEqual(res['takes_count'], 3)
        self.assertEqual(len(res['jobs']), 3)
        self.assertEqual(len(self.posts()), 3)
        # Retrying the same key returns existing receipts without extra submissions.
        again = self.render(key='multi-take', takes_count=3)
        self.assertEqual(len(self.posts()), 3)
        self.assertEqual([j['job']['id'] for j in again['jobs']], [j['job']['id'] for j in res['jobs']])

    def test_lost_reply_and_restart_never_resubmit(self):
        def lost(request):
            self.accept(request)
            return None
        self.host.routes[('POST', '/prompt')] = lost
        first = self.render()
        self.assertEqual(first['state'], 'needs_reconciliation')
        self.jobs = NativeJobs(self.client, Path(self.temp.name))
        second = self.render()
        status = self.jobs.status(JobHandle.model_validate(second['job']))
        self.assertEqual(status['state'], 'queued')
        self.assertEqual(len(self.posts()), 1)

    def test_absent_evidence_stays_held_without_new_submission(self):
        result = self.render()
        self.queue['queue_pending'] = []
        status = self.jobs.status(JobHandle.model_validate(result['job']))
        self.assertEqual(status['state'], 'needs_reconciliation')
        self.assertEqual(len(self.posts()), 1)

    def test_unrelated_queue_evidence_is_rejected(self):
        result = self.render()
        self.queue['queue_pending'][0][2] = {'unrelated': dict(class_type='Other', inputs={})}
        status = self.jobs.status(JobHandle.model_validate(result['job']))
        self.assertEqual(status['state'], 'needs_reconciliation')

    def test_completed_history_is_summarized_by_default_and_optional_full(self):
        result = self.render()
        row = self.queue['queue_pending'][0]
        self.history[row[1]] = {'prompt': row, 'status': {'status_str': 'success', 'completed': True, 'messages': []}, 'outputs': {'9': {'videos': []}}}
        self.queue['queue_pending'] = []
        compact = self.jobs.status(JobHandle.model_validate(result['job']), include_history=False)
        self.assertEqual(compact['state'], 'succeeded')
        self.assertTrue(compact['execution_completed'])
        self.assertNotIn('history', compact['data'])
        self.assertEqual(compact['data']['history_summary']['output_nodes'], ['9'])

        full = self.jobs.status(JobHandle.model_validate(result['job']), include_history=True)
        self.assertIn('history', full['data'])

    def test_history_graph_with_comfyui_numeric_coercion_is_still_ours(self):
        self.api['9']['inputs'].update(fps=24, strength=1, seed=7)
        result = self.render()
        row = copy.deepcopy(self.queue['queue_pending'][0])
        row[2]['9']['inputs'].update(fps=24.0, strength=1.0)
        self.history[row[1]] = {'prompt': row, 'status': {'status_str': 'success', 'completed': True, 'messages': []}, 'outputs': {}}
        self.queue['queue_pending'] = []
        status = self.jobs.status(JobHandle.model_validate(result['job']))
        self.assertEqual(status['state'], 'succeeded')
        self.assertEqual(len(self.posts()), 1)

    def test_history_graph_with_a_different_value_is_still_rejected(self):
        self.api['9']['inputs'].update(strength=1)
        result = self.render()
        row = copy.deepcopy(self.queue['queue_pending'][0])
        row[2]['9']['inputs'].update(strength=1.5)
        self.history[row[1]] = {'prompt': row, 'status': {'status_str': 'success', 'completed': True, 'messages': []}, 'outputs': {}}
        self.queue['queue_pending'] = []
        self.assertEqual(self.jobs.status(JobHandle.model_validate(result['job']))['state'], 'needs_reconciliation')

    def test_new_request_content_cannot_reuse_an_accepted_key(self):
        self.render()
        self.line['boxes'][0]['prompt'] = 'Different'
        self.context['timeline'] = self.line
        with self.assertRaisesRegex(StudioError, 'key'):
            self.render()
        self.assertEqual(len(self.posts()), 1)

    def test_cancellation_does_not_clear_unrelated_queue(self):
        result = self.render()
        with self.assertRaisesRegex(StudioError, 'scoped'):
            self.jobs.cancel(JobHandle.model_validate(result['job']))
        self.assertFalse(any(r['path'] in ('/interrupt', '/queue') and r['method'] == 'POST' for r in self.host.requests))

    def test_rebuild_requires_matching_receipt_and_only_changes_submitted_graph(self):
        receipt = dict(box='a', fingerprint='c' * 64)
        self.host.routes[('POST', '/h3c/timeline/regeneration')] = (200, dict(ok=True, needs_rebuild=True, receipt=receipt))
        with self.assertRaisesRegex(StudioError, 'receipt'):
            self.render()
        self.assertEqual(self.posts(), [])
        selection = dict(kind='boxes', ids=['a'], rebuild_continuity=receipt)
        plan = self.jobs.prepare(self.target, self.revision, selection)
        self.jobs.submit_video(self.target, self.revision, selection, plan['plan_sha256'], 'consent')
        self.assertEqual(json.loads(self.submitted['prompt']['2']['inputs']['timeline'])['rebuild_continuity'], receipt)
        self.assertNotIn('rebuild_continuity', self.line)

    def test_saved_take_is_skipped_and_unrelated_output_is_not_submitted(self):
        self.context['native_status']['boxes'][0]['status'] = 'outdated'
        with self.assertRaisesRegex(StudioError, 'eligible'):
            self.render()
        self.context['native_status']['boxes'][0]['status'] = 'missing'
        self.api['other'] = dict(class_type='UnrelatedOutput', inputs={})
        self.render()
        self.assertNotIn('other', self.submitted['prompt'])

    def test_native_preparation_carries_host_verified_audio_bindings(self):
        assets = [dict(file=dict(filename='recording.wav', type='input', subfolder=''), sha256='a' * 64,
                       bindings=[dict(kind='loader', node='audio', input='audio', slot='audio1')])]
        self.context['assets'] = assets
        self.plan()
        request = next(r for r in self.host.requests if r['path'] == '/h3c/timeline/prepare')
        self.assertEqual(json.loads(request['body'])['assets'], assets)

    def test_prepare_selects_insert_flf2va_edit_skips_replace_and_respects_bypass(self):
        self.line = dict(
            version=1,
            requires=['join-bridges-1'],
            boxes=[
                dict(id='a', frames=68, seed=1, prompt='A'),
                dict(id='b', frames=68, seed=2, cut=True, prompt='B'),
                dict(id='c', frames=68, seed=3, cut=True, prompt='C'),
                dict(id='d', frames=68, seed=4, cut=True, prompt='D'),
                dict(id='e', frames=68, seed=5, cut=True, prompt='E'),
                dict(id='f', frames=68, seed=6, cut=True, prompt='F'),
            ],
            bridges=[
                dict(before='b', mode='replace', left=14, right=15, seed=10, prompt='Legacy replace'),
                dict(before='c', mode='edit', left=18, right=19, seed=11, prompt='Bypassed edit', bypass=True),
                dict(before='d', mode='flf2va', frames=37, seed=12, prompt='FLF2VA insert'),
                dict(before='e', mode='edit', left=18, right=19, seed=13, prompt='Active edit'),
                dict(before='f', mode='insert', frames=29, seed=14, prompt='Bypassed via timeline only', bypass=True),
            ],
        )
        self.context['timeline'] = self.line
        self.context['native_status'] = {
            'boxes': [dict(id=box['id'], status='done', index=i + 1) for i, box in enumerate(self.line['boxes'])],
            'bridges': [
                dict(box='b', mode='replace', status='missing'),
                dict(box='c', mode='edit', bypass=True, status='missing'),
                dict(box='d', mode='flf2va', bypass=False, status='missing'),
                dict(box='e', mode='edit', bypass=False, status='missing'),
                dict(box='f', mode='insert', status='missing'),
            ],
        }

        # kind='all' skips legacy replace (b) and bypassed edit (c), picking flf2va (d) first.
        plan1 = self.plan({'kind': 'all'})
        self.assertEqual(plan1['plan']['unit'], {'kind': 'bridge', 'id': 'd'})

        # Once flf2va (d) is done, kind='all' picks active edit (e).
        self.context['native_status']['bridges'][2]['status'] = 'done'
        plan2 = self.plan({'kind': 'all'})
        self.assertEqual(plan2['plan']['unit'], {'kind': 'bridge', 'id': 'e'})

        # Once active edit (e) is done, kind='all' skips both bypassed bridges (c, f) and legacy replace (b).
        self.context['native_status']['bridges'][3]['status'] = 'done'
        plan3 = self.plan({'kind': 'all'})
        self.assertIsNone(plan3['plan']['unit'])

        # Explicit kind='bridges' STILL renders a bypassed bridge on demand.
        plan_bypassed = self.plan({'kind': 'bridges', 'ids': ['c']})
        self.assertEqual(plan_bypassed['plan']['unit'], {'kind': 'bridge', 'id': 'c'})
        res = self.render(key='render-bypassed-edit', selection={'kind': 'bridges', 'ids': ['c']})
        self.assertEqual(res['state'], 'accepted')
        submitted_tl = json.loads(self.submitted['prompt']['2']['inputs']['timeline'])
        self.assertEqual(submitted_tl['render_bridge'], 'c')

        # Explicit kind='bridges' on timeline-bypassed insert bridge (f) also works.
        plan_f = self.plan({'kind': 'bridges', 'ids': ['f']})
        self.assertEqual(plan_f['plan']['unit'], {'kind': 'bridge', 'id': 'f'})

        # Explicit kind='bridges' on legacy replace (b) stays skipped (unit=None).
        plan_replace = self.plan({'kind': 'bridges', 'ids': ['b']})
        self.assertIsNone(plan_replace['plan']['unit'])

    def test_all_selection_with_include_outdated_uses_batch_plan_and_sets_unfreeze_ending(self):
        self.line['boxes'].append(dict(id='b', frames=34, seed=3, prompt='B'))
        self.context['native_status']['boxes'] = [
            dict(id='a', status='outdated', index=1),
            dict(id='b', status='missing', index=2),
        ]
        self.host.routes[('POST', '/h3c/timeline/regeneration')] = (
            200,
            dict(ok=True, needs_rebuild=True, receipt=dict(box='a', fingerprint='c' * 64)),
        )
        steps = [
            dict(kind='box', id='a', number=1, role='outdated', reason='Prompt changed', unfreeze_ending=True, defer_full_video=True),
            dict(kind='box', id='b', number=2, role='unrendered', reason='', unfreeze_ending=False, defer_full_video=False),
        ]
        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = (
            200,
            dict(
                ok=True,
                outdated_items=[dict(key='box:a', kind='box', id='a', number=1, label='Clip 1', reason='Prompt changed', deferred=False)],
                steps=steps,
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            ),
        )
        sel = VideoSelection(kind='all', include_outdated=True).wire_native()
        self.assertEqual(sel, {'kind': 'all', 'include_outdated': True})
        planned = self.jobs.prepare(self.target, self.revision, sel)
        self.assertEqual(planned['plan']['unit'], {'kind': 'box', 'id': 'a', 'index': 1})
        self.assertFalse(planned['plan']['blocked'])
        self.assertIsNone(planned['plan']['preflight'])
        self.assertEqual(
            planned['plan']['batch_plan'],
            dict(
                total_steps=2,
                outdated_count=1,
                steps=steps,
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            ),
        )
        res = self.jobs.submit_video(self.target, self.revision, sel, planned['plan_sha256'], 'batch-outdated-1')
        self.assertEqual(res['state'], 'accepted')
        submitted_tl = json.loads(self.submitted['prompt']['2']['inputs']['timeline'])
        self.assertEqual(submitted_tl['render_box'], 1)
        self.assertTrue(submitted_tl['unfreeze_ending'])
        self.assertNotIn('unfreeze_ending', self.line)
        self.assertNotIn('render_box', self.line)
        self.assertFalse(any(r['path'] == '/h3c/timeline/regeneration' for r in self.host.requests))
        bp_req = next(r for r in self.host.requests if r['path'] == '/h3c/timeline/batch-plan')
        bp_body = json.loads(bp_req['body'])
        self.assertEqual(bp_body['name'], 'native-study')
        self.assertEqual(bp_body['timeline_node'], '2')
        self.assertEqual(json.loads(bp_body['timeline'])['boxes'][0]['id'], 'a')

    def test_all_selection_with_include_outdated_maps_layer_bridge_empty_and_error(self):
        sel = {'kind': 'all', 'include_outdated': True}
        for step, expected_unit in (
            (dict(kind='layer', id='layer-b', box_id='a', box_number=1, label='1.2', role='outdated', defer_full_video=False), {'kind': 'layer', 'id': 'layer-b'}),
            (dict(kind='bridge', id='b', number=2, mode='edit', role='affected', defer_full_video=False), {'kind': 'bridge', 'id': 'b'}),
            (None, None),
        ):
            with self.subTest(step=step):
                self.host.routes[('POST', '/h3c/timeline/batch-plan')] = (
                    200,
                    dict(ok=True, outdated_items=[], steps=[step] if step else [], affected_replacements=[], skip_outdated_blocked=dict(blocked=False, blockers=[])),
                )
                planned = self.jobs.prepare(self.target, self.revision, sel)
                self.assertEqual(planned['plan']['unit'], expected_unit)
                self.assertFalse(planned['plan']['blocked'])

        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = (200, dict(ok=False, error='boom'))
        with self.assertRaisesRegex(StudioError, 'boom'):
            self.jobs.prepare(self.target, self.revision, sel)

    def test_boxes_selection_with_unfreeze_ending_and_conflict_with_rebuild_continuity(self):
        receipt = dict(box='a', fingerprint='c' * 64)
        self.host.routes[('POST', '/h3c/timeline/regeneration')] = (
            200,
            dict(ok=True, needs_rebuild=True, receipt=receipt),
        )
        sel = VideoSelection(kind='boxes', ids=['a'], unfreeze_ending=True).wire_native()
        self.assertEqual(sel, {'kind': 'boxes', 'ids': ['a'], 'unfreeze_ending': True})
        planned = self.jobs.prepare(self.target, self.revision, sel)
        self.assertEqual(planned['plan']['unit'], {'kind': 'box', 'id': 'a', 'index': 1})
        self.assertFalse(planned['plan']['blocked'])
        self.assertIsNone(planned['plan']['preflight'])
        res = self.jobs.submit_video(self.target, self.revision, sel, planned['plan_sha256'], 'unfreeze-box-a')
        self.assertEqual(res['state'], 'accepted')
        submitted_tl = json.loads(self.submitted['prompt']['2']['inputs']['timeline'])
        self.assertEqual(submitted_tl['render_box'], 1)
        self.assertTrue(submitted_tl['unfreeze_ending'])
        self.assertNotIn('unfreeze_ending', self.line)
        self.assertFalse(any(r['path'] == '/h3c/timeline/regeneration' for r in self.host.requests))

        conflict_sel = VideoSelection(kind='boxes', ids=['a'], unfreeze_ending=True, rebuild_continuity=receipt).wire_native()
        with self.assertRaises(StudioError) as ctx:
            self.jobs.prepare(self.target, self.revision, conflict_sel)
        self.assertEqual(ctx.exception.code, 'invalid_arguments')

    def test_managed_selection_rejects_unfreeze_ending_and_accepts_include_outdated(self):
        self.assertEqual(VideoSelection(kind='all', include_outdated=True).wire_managed(), {'kind': 'all'})
        with self.assertRaises(StudioError) as ctx:
            VideoSelection(kind='boxes', ids=['a'], unfreeze_ending=True).wire_managed()
        self.assertEqual(ctx.exception.code, 'unsupported_target_operation')

    def test_all_selection_with_include_outdated_skips_legacy_replace_bridges(self):
        sel = {'kind': 'all', 'include_outdated': True}
        replace_step = dict(kind='bridge', id='b', number=2, mode='replace', role='unrendered', defer_full_video=True)
        flf2va_step = dict(kind='bridge', id='c', number=3, mode='flf2va', role='unrendered', defer_full_video=False)

        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = (
            200,
            dict(
                ok=True,
                outdated_items=[],
                steps=[replace_step, flf2va_step],
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            ),
        )
        planned = self.jobs.prepare(self.target, self.revision, sel)
        self.assertEqual(planned['plan']['unit'], {'kind': 'bridge', 'id': 'c'})
        self.assertEqual(planned['plan']['batch_plan']['steps'], [flf2va_step])
        self.assertEqual(planned['plan']['batch_plan']['total_steps'], 1)

        self.host.routes[('POST', '/h3c/timeline/batch-plan')] = (
            200,
            dict(
                ok=True,
                outdated_items=[],
                steps=[replace_step],
                affected_replacements=[],
                skip_outdated_blocked=dict(blocked=False, blockers=[]),
            ),
        )
        planned_empty = self.jobs.prepare(self.target, self.revision, sel)
        self.assertIsNone(planned_empty['plan']['unit'])
        self.assertEqual(planned_empty['plan']['batch_plan']['steps'], [])
        self.assertEqual(planned_empty['plan']['batch_plan']['total_steps'], 0)

    def test_60s_active_wait_uses_bounded_backoff_queue_first_and_zero_writes(self):
        result = self.render(key='long-wait-render')
        handle = JobHandle.model_validate(result['job'])
        # Transition accepted -> queued once before measuring steady-state active wait.
        self.assertEqual(self.jobs.status(handle)['state'], 'queued')

        tools = StudioTools(self.client, None, Path(self.temp.name))
        self.host.requests.clear()

        clock = {'now': 100.0}
        sleeps = []
        progress = []

        class FakeCtx:
            async def report_progress(self, elapsed, total, message):
                progress.append((elapsed, total, message))

        async def fake_sleep(delay):
            sleeps.append(delay)
            clock['now'] += delay

        writes = 0
        orig_write = tools.jobs.store.write

        def counted_write(key, value):
            nonlocal writes
            writes += 1
            return orig_write(key, value)

        tools.jobs.store.write = counted_write
        with (
            mock.patch('h3c_mcp.tools.jobs.time.monotonic', side_effect=lambda: clock['now']),
            mock.patch('h3c_mcp.tools.jobs.anyio.sleep', side_effect=fake_sleep),
            mock.patch('h3c_mcp.receipts.os.fsync', wraps=os.fsync) as fsync_spy,
        ):
            status = anyio.run(lambda: tools.h3_job_status(handle, wait_seconds=60, ctx=FakeCtx()))

        self.assertEqual(status['state'], 'queued')
        self.assertLessEqual(len(self.host.requests), 20)
        self.assertTrue(self.host.requests)
        self.assertTrue(all(r['method'] == 'GET' and r['path'] == '/queue' for r in self.host.requests))
        self.assertEqual(writes, 0)
        self.assertEqual(fsync_spy.call_count, 0)
        self.assertEqual(sleeps[:5], [0.5, 1.0, 2.0, 4.0, 5.0])
        self.assertAlmostEqual(sum(sleeps), 60.0)
        self.assertEqual(len(progress), len(sleeps))

    def test_state_transitions_write_and_fsync_once_per_transition(self):
        # Success path: accepted -> queued -> running -> succeeded
        res_ok = self.render(key='trans-ok')
        handle_ok = JobHandle.model_validate(res_ok['job'])
        row_ok = self.queue['queue_pending'][0]

        writes = 0
        orig_write = self.jobs.store.write

        def counted_write(key, value):
            nonlocal writes
            writes += 1
            return orig_write(key, value)

        self.jobs.store.write = counted_write
        with mock.patch('h3c_mcp.receipts.os.fsync', wraps=os.fsync) as fsync_spy:
            # accepted -> queued (1 write, 1 fsync)
            self.assertEqual(self.jobs.status(handle_ok)['state'], 'queued')
            self.assertEqual((writes, fsync_spy.call_count), (1, 1))
            # repeated queued (0 writes, 0 fsyncs)
            self.assertEqual(self.jobs.status(handle_ok)['state'], 'queued')
            self.assertEqual((writes, fsync_spy.call_count), (1, 1))

            # queued -> running (1 write, 1 fsync)
            self.queue['queue_pending'] = []
            self.queue['queue_running'] = [row_ok]
            self.assertEqual(self.jobs.status(handle_ok)['state'], 'running')
            self.assertEqual((writes, fsync_spy.call_count), (2, 2))
            # repeated running (0 writes, 0 fsyncs)
            self.assertEqual(self.jobs.status(handle_ok)['state'], 'running')
            self.assertEqual((writes, fsync_spy.call_count), (2, 2))

            # running -> succeeded (1 write, 1 fsync)
            self.queue['queue_running'] = []
            self.history[row_ok[1]] = {'prompt': row_ok, 'status': {'status_str': 'success', 'completed': True}, 'outputs': {}}
            self.assertEqual(self.jobs.status(handle_ok)['state'], 'succeeded')
            self.assertEqual((writes, fsync_spy.call_count), (3, 3))
            # terminal replay (0 writes, 0 fsyncs)
            self.assertEqual(self.jobs.status(handle_ok)['state'], 'succeeded')
            self.assertEqual((writes, fsync_spy.call_count), (3, 3))

        persisted_ok = self.jobs.store.load('trans-ok')
        self.assertEqual(persisted_ok['state'], 'succeeded')
        self.assertTrue(persisted_ok['execution_completed'])
        self.assertIn('history', persisted_ok)

        # Failure path: running -> failed
        self.jobs.store.write = orig_write
        res_fail = self.render(key='trans-fail')
        handle_fail = JobHandle.model_validate(res_fail['job'])
        row_fail = self.queue['queue_pending'].pop(0)
        self.queue['queue_running'] = [row_fail]
        self.assertEqual(self.jobs.status(handle_fail)['state'], 'running')

        writes = 0
        self.jobs.store.write = counted_write
        with mock.patch('h3c_mcp.receipts.os.fsync', wraps=os.fsync) as fsync_spy:
            self.queue['queue_running'] = []
            self.history[row_fail[1]] = {'prompt': row_fail, 'status': {'status_str': 'error', 'completed': False}, 'outputs': {}}
            self.assertEqual(self.jobs.status(handle_fail)['state'], 'failed')
            self.assertEqual((writes, fsync_spy.call_count), (1, 1))
            self.assertEqual(self.jobs.status(handle_fail)['state'], 'failed')
            self.assertEqual((writes, fsync_spy.call_count), (1, 1))

        persisted_fail = self.jobs.store.load('trans-fail')
        self.assertEqual(persisted_fail['state'], 'failed')
        self.assertIn('history', persisted_fail)

    def test_status_loads_receipt_at_most_once_per_poll(self):
        result = self.render(key='single-load')
        handle = JobHandle.model_validate(result['job'])
        loads = 0
        orig_load = self.jobs.store.load

        def counted_load(key):
            nonlocal loads
            loads += 1
            return orig_load(key)

        self.jobs.store.load = counted_load
        self.assertEqual(self.jobs.status(handle)['state'], 'queued')
        self.assertEqual(loads, 1)
        self.assertEqual(self.jobs.status(handle)['state'], 'queued')
        self.assertEqual(loads, 2)

        bad = JobHandle(kind='video', id='wrong-id', target=self.target, request_key='single-load')
        with self.assertRaises(StudioError) as err:
            self.jobs.status(bad)
        self.assertEqual(err.exception.code, 'receipt_conflict')
        self.assertEqual(loads, 3)

    def test_owned_short_circuits_unrelated_rows_uses_cached_digest_and_supports_legacy_receipts(self):
        self.api['9']['inputs'].update(fps=24, strength=1)
        result = self.render(key='owned-opt')
        handle = JobHandle.model_validate(result['job'])
        record = self.jobs.store.load('owned-opt')
        self.assertIn('settled_prompt_sha256', record)
        self.assertNotIn('settled_prompt_sha256', result['data'])

        owned_row = copy.deepcopy(self.queue['queue_pending'][0])
        owned_row[2]['9']['inputs'].update(fps=24.0, strength=1.0)
        unrelated_id_row = [0, 'other-prompt-id', {'huge': 'graph'}, {'h3c_agent': record['provenance']}, ['9']]
        unrelated_prov_row = [0, owned_row[1], {'huge': 'graph2'}, {'h3c_agent': {'request_id': 'other'}}, ['9']]
        self.queue['queue_pending'] = [unrelated_id_row, unrelated_prov_row, owned_row]

        settled_inputs = []
        orig_settled = jobs_module.settled

        def spy_settled(value):
            settled_inputs.append(value)
            return orig_settled(value)

        with (
            mock.patch.object(jobs_module, 'settled', side_effect=spy_settled),
            mock.patch.object(jobs_module, 'digest', wraps=jobs_module.digest) as digest_spy,
        ):
            # Rejects unrelated rows without hashing their row[2].
            self.assertFalse(self.jobs._owned(unrelated_id_row, record))
            self.assertFalse(self.jobs._owned(unrelated_prov_row, record))
            self.assertEqual(settled_inputs, [])
            self.assertEqual(digest_spy.call_count, 0)

            # Steady-state poll hashes only the matching remote row[2], not local record['body']['prompt'].
            status = self.jobs.status(handle)
            self.assertEqual(status['state'], 'queued')
            self.assertEqual(digest_spy.call_count, 1)
            self.assertNotIn(unrelated_id_row[2], settled_inputs)
            self.assertNotIn(unrelated_prov_row[2], settled_inputs)
            self.assertEqual(settled_inputs[0], owned_row[2])

        # Legacy receipt without settled_prompt_sha256 falls back lazily and still accepts coerced prompts.
        legacy = self.jobs.store.load('owned-opt')
        legacy.pop('settled_prompt_sha256', None)
        self.jobs.store.write('owned-opt', legacy)
        with mock.patch.object(jobs_module, 'digest', wraps=jobs_module.digest) as legacy_digest_spy:
            self.assertEqual(self.jobs.status(handle)['state'], 'queued')
            self.assertEqual(legacy_digest_spy.call_count, 2)

    def test_reconciling_state_checks_history_before_queue(self):
        result = self.render(key='reconcile-order')
        handle = JobHandle.model_validate(result['job'])
        record = self.jobs.store.load('reconcile-order')
        record['state'] = 'needs_reconciliation'
        self.jobs.store.write('reconcile-order', record)

        self.host.requests.clear()
        self.assertEqual(self.jobs.status(handle)['state'], 'queued')
        paths = [r['path'] for r in self.host.requests]
        self.assertEqual(paths, ['/history/' + handle.id, '/queue'])

    def test_fallback_plan_skips_standalone_disabled_boxes_and_adjacent_bridges(self):
        self.line = dict(
            version=1,
            requires=['clip-edits-1'],
            boxes=[
                dict(id='a', frames=22, seed=1, prompt='A'),
                dict(id='b', frames=22, seed=2, prompt='B', cut=True, disabled=True),
                dict(id='c', frames=22, seed=3, prompt='C', cut=True, new_scene=True),
            ],
            bridges=[
                dict(before='b', frames=22, seed=4, prompt='AB', mode='insert'),
                dict(before='c', frames=22, seed=5, prompt='BC', mode='insert'),
            ],
        )
        self.api['2']['inputs']['timeline'] = json.dumps(self.line)
        self.context['timeline'] = self.line
        self.context['native_status'] = {
            'boxes': [
                dict(id='a', status='done', index=1),
                dict(id='b', status='disabled', index=2),
                dict(id='c', status='done', index=3),
            ],
            'bridges': [
                dict(box='b', mode='insert', status='disabled'),
                dict(box='c', mode='insert', status='disabled'),
            ],
        }
        planned = self.plan({'kind': 'all'})
        self.assertIsNone(planned['plan']['unit'])

        # Explicit selection of disabled box still works.
        explicit_box = self.plan({'kind': 'boxes', 'ids': ['b']})
        self.assertEqual(explicit_box['plan']['unit'], dict(kind='box', id='b', index=2))

        # Explicit selection of disabled-adjacent bridge still works.
        explicit_bridge = self.plan({'kind': 'bridges', 'ids': ['b']})
        self.assertEqual(explicit_bridge['plan']['unit'], dict(kind='bridge', id='b'))

    def test_fallback_plan_schedules_disabled_prerequisite_and_enabled_bridges(self):
        self.line = dict(
            version=1,
            requires=['clip-edits-1'],
            boxes=[
                dict(id='a', frames=22, seed=1, prompt='A', disabled=True),
                dict(id='b', frames=17, seed=2, prompt='B', cut=False),
                dict(id='c', frames=22, seed=3, prompt='C', cut=True),
            ],
            bridges=[
                dict(before='b', frames=22, seed=4, prompt='AB', mode='insert'),
                dict(before='c', frames=22, seed=5, prompt='BC', mode='insert'),
            ],
        )
        self.api['2']['inputs']['timeline'] = json.dumps(self.line)
        self.context['timeline'] = self.line
        self.context['native_status'] = {
            'boxes': [
                dict(id='a', status='next', index=1, disabled_prerequisite=True),
                dict(id='b', status='pending', index=2),
                dict(id='c', status='done', index=3),
            ],
            'bridges': [
                dict(box='b', mode='insert', status='disabled'),
                dict(box='c', mode='insert', status='pending'),
            ],
        }
        planned = self.plan({'kind': 'all'})
        self.assertEqual(planned['plan']['unit'], dict(kind='box', id='a', index=1))

        # Once boxes a, b, c are done, fallback skips disabled-adjacent bridge 'b' and picks enabled bridge 'c'.
        self.context['native_status']['boxes'][0]['status'] = 'done'
        self.context['native_status']['boxes'][1]['status'] = 'done'
        planned_br = self.plan({'kind': 'all'})
        self.assertEqual(planned_br['plan']['unit'], dict(kind='bridge', id='c'))

    def test_fallback_bfs_real_memories_layer_memories_and_same_scene_replay_without_preseeded_flag(self):
        # Non-adjacent memories: [{"box": "a", "frame": 0}] with new_scene=True; native_status has NO disabled_prerequisite flag.
        self.line = dict(
            version=1,
            requires=['clip-edits-1'],
            boxes=[
                dict(id='a', frames=22, seed=1, prompt='A', disabled=True),
                dict(id='b', frames=22, seed=2, prompt='B', cut=True, new_scene=True),
                dict(id='c', frames=22, seed=3, prompt='C', cut=True, new_scene=True,
                     memory='selected', memories=[dict(box='a', frame=0)]),
            ],
            bridges=[],
        )
        self.api['2']['inputs']['timeline'] = json.dumps(self.line)
        self.context['timeline'] = self.line
        self.context['native_status'] = {
            'boxes': [
                dict(id='a', status='disabled', index=1),
                dict(id='b', status='done', index=2),
                dict(id='c', status='pending', index=3),
            ],
            'bridges': [],
        }
        planned = self.plan({'kind': 'all'})
        self.assertEqual(planned['plan']['unit'], dict(kind='box', id='a', index=1))

        # Enabled-clip layers[].memories referencing a non-adjacent disabled clip
        self.line = dict(
            version=1,
            requires=['clip-edits-1', 'video-layers-1'],
            boxes=[
                dict(id='a', frames=22, seed=1, prompt='A', disabled=True),
                dict(id='b', frames=22, seed=2, prompt='B', cut=True, new_scene=True),
                dict(
                    id='c', frames=22, seed=3, prompt='C', cut=True, new_scene=True, memory='off',
                    layers=[dict(id='l1', prompt='Alt', seed=10, memory='selected', memories=[dict(box='a', frame=0)])],
                ),
            ],
            bridges=[],
        )
        self.api['2']['inputs']['timeline'] = json.dumps(self.line)
        self.context['timeline'] = self.line
        planned_layer_mem = self.plan({'kind': 'all'})
        self.assertEqual(planned_layer_mem['plan']['unit'], dict(kind='box', id='a', index=1))

        # Same-scene predecessor replay (cut=True, new_scene=False, memory='scene') pulls disabled predecessor
        self.line = dict(
            version=1,
            requires=['clip-edits-1'],
            boxes=[
                dict(id='a', frames=22, seed=1, prompt='A', disabled=True),
                dict(id='b', frames=22, seed=2, prompt='B', cut=True, new_scene=False, memory='scene'),
            ],
            bridges=[],
        )
        self.api['2']['inputs']['timeline'] = json.dumps(self.line)
        self.context['timeline'] = self.line
        self.context['native_status'] = {
            'boxes': [
                dict(id='a', status='disabled', index=1),
                dict(id='b', status='pending', index=2),
            ],
            'bridges': [],
        }
        planned_replay = self.plan({'kind': 'all'})
        self.assertEqual(planned_replay['plan']['unit'], dict(kind='box', id='a', index=1))

    def test_fallback_bfs_tracks_mode_gap_loop_priority_and_take_refs(self):
        # Tracks mode: gap breaks cut:false continuation, loop_to_start uses track priority at frame 0,
        # and box-id source_take / audio_source_take / freeze.source_take pull disabled prerequisites.
        self.line = dict(
            version=1,
            requires=['clip-edits-1'],
            tracks=[dict(id='v1', name='V1'), dict(id='v2', name='V2')],
            boxes=[
                dict(id='a_gap', track='v1', start=0, frames=22, seed=1, prompt='AG', disabled=True),
                # Gap between 22 and 40 breaks continuation from a_gap
                dict(id='a2', track='v1', start=40, frames=22, seed=2, prompt='A2', cut=False, new_scene=True, memory='off'),
                # Higher priority track v2 at frame 0 pulled by loop_to_start on last clip b_last
                dict(id='b_first', track='v2', start=0, frames=22, seed=3, prompt='BF', disabled=True),
                dict(id='b_audio', track='v2', start=22, frames=22, seed=4, prompt='BA', cut=True, new_scene=True, disabled=True),
                dict(id='b_last', track='v2', start=60, frames=22, seed=5, prompt='BL', cut=True, new_scene=True,
                     memory='off', loop_to_start=True, audio_source_take='b_audio'),
            ],
            bridges=[],
        )
        self.api['2']['inputs']['timeline'] = json.dumps(self.line)
        self.context['timeline'] = self.line
        self.context['native_status'] = {
            'boxes': [
                dict(id='a_gap', status='disabled', index=1),
                dict(id='a2', status='done', index=2),
                dict(id='b_first', status='disabled', index=3),
                dict(id='b_audio', status='disabled', index=4),
                dict(id='b_last', status='pending', index=5),
            ],
            'bridges': [],
        }
        # a_gap is NOT scheduled (gap broke continuation); b_first IS scheduled (loop_to_start priority)
        planned1 = self.plan({'kind': 'all'})
        self.assertEqual(planned1['plan']['unit'], dict(kind='box', id='b_first', index=3))

        # Once b_first is done, b_audio IS scheduled (audio_source_take)
        self.context['native_status']['boxes'][2]['status'] = 'done'
        planned2 = self.plan({'kind': 'all'})
        self.assertEqual(planned2['plan']['unit'], dict(kind='box', id='b_audio', index=4))


