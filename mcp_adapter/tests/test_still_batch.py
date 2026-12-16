import copy
import json
import tempfile
import unittest
from pathlib import Path

from tests.support import FixtureStudio
from h3c_mcp.jobs import NativeJobs, _is_last_frame_disabled
from h3c_mcp.tools import JobHandle, StudioTools, Target
from h3c_mcp.tools.stills import StillBatchItem
from h3c_mcp.transport import StudioClient, StudioError


class StillBatchTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = StudioClient(self.host.url, roots=[Path(self.temp.name)])
        self.addCleanup(self.client.close)
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.revision = dict(project=1, snapshot=1)
        self.recipe = dict(version=2, adapter='pixels', output=['10', 0], bindings={'prompt': {'node': '10', 'input': 'prompt'}})
        self.line = dict(
            version=1,
            boxes=[
                dict(
                    id='b1',
                    frames=73,
                    cut=True,
                    prompt='[Shot 1] Opening hall.\n[Shot 2] At 0:01.500, the camera cuts to a new shot. Close up.',
                    previews=[
                        dict(target=dict(kind='first'), frame=0, still_prompt='Manual hall opening.', still_seed=77, still_continuity='off'),
                    ],
                ),
                dict(
                    id='b2',
                    frames=73,
                    cut=False,  # continues b1 -> b1:last disabled, b2:first active
                    prompt='Walking down stairs.',
                ),
                dict(
                    id='b3',
                    frames=73,
                    cut=True,  # cut -> b2:last enabled
                    prompt='Exterior street.',
                    previews=[
                        dict(target=dict(kind='first'), frame=0, guide=dict(filename='g.png', subfolder='h3_previews', type='output')),
                    ],
                ),
                dict(
                    id='b4',
                    frames=73,
                    cut=True,
                    imported=True,
                    prompt='Imported clip.',
                ),
            ],
            still_prompt_preparation=dict(
                version=1,
                instructions='inst',
                source=None,
                prompts=[
                    dict(
                        id='b2:first',
                        members=[dict(box='b2', target=dict(kind='first'))],
                        prompt='Prepared stairs entry still.',
                        components=dict(subject='a', setting='b', style='c', lighting='d', color='e', camera='f'),
                        issues=[],
                    ),
                ],
            ),
        )
        self.api = {'2': dict(class_type='H3C_Timeline', inputs=dict(name='seq1', timeline=json.dumps(self.line)))}
        self.native_status = {'boxes': [dict(id=b['id'], status='pending') for b in self.line['boxes']], 'bridges': []}
        self.context = dict(
            target=self.target.wire(),
            revision=self.revision,
            name='seq1',
            timeline=self.line,
            settings={'context_frames': 39},
            outputs=['10'],
            workflow=dict(api=self.api, ui={'nodes': []}, timeline_node='2'),
            native_status=self.native_status,
        )
        self.host.routes[('POST', '/h3c/agent/projects/context')] = lambda r: (200, copy.deepcopy(self.context))
        self.prepared_bodies = []
        self.prompt_counter = 0
        self.host.routes[('POST', '/h3c/stills/prepare')] = self._prepare
        self.host.routes[('POST', '/prompt')] = self._accept_prompt
        self.host.routes[('POST', '/h3c/stills/result')] = self._still_result
        self.jobs = NativeJobs(self.client, Path(self.temp.name))
        self.tools = StudioTools(self.client, None, state_dir=Path(self.temp.name))

    def _prepare(self, request):
        body = json.loads(request['body'])
        self.prepared_bodies.append(body)
        self.prompt_counter += 1
        pid = f'00000000-0000-4000-8000-{self.prompt_counter:012d}'
        return 200, dict(
            ok=True,
            prompt_id=pid,
            prompt={'h3c_still_output': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': f'h3_previews/still_{pid}'}}},
            outputs=['h3c_still_output'],
            provenance=dict(box=body['box'], target=body.get('target'), prompt=body.get('prompt')),
        )

    def _accept_prompt(self, request):
        body = json.loads(request['body'])
        return 200, {'prompt_id': body['prompt_id']}

    def _still_result(self, request):
        body = json.loads(request['body'])
        return 200, dict(
            ok=True,
            state='complete',
            images=[dict(file=dict(filename='out.png', subfolder='h3_previews', type='output'), batch_index=0)],
            provenance=body['provenance'],
        )

    def _posts(self, path):
        return [r for r in self.host.requests if r['method'] == 'POST' and r['path'] == path]

    def test_dry_run_plans_chronologically_and_skips_disabled_continuous_last(self):
        res = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'batch-1', scope='missing', dry_run=True,
        )
        self.assertTrue(res['dry_run'])
        self.assertEqual(res['submitted_count'], 0)
        self.assertEqual(self._posts('/h3c/stills/prepare'), [])
        self.assertEqual(self._posts('/prompt'), [])

        planned_keys = [(item['box'], item['target']['kind'], item['target'].get('shot')) for item in res['planned']]
        self.assertEqual(
            planned_keys,
            [
                ('b1', 'first', None),
                ('b1', 'shot', 2),
                ('b2', 'first', None),
                ('b2', 'last', None),
                ('b3', 'last', None),
            ],
        )
        self.assertEqual(res['planned'][0]['prompt_source'], 'manual')
        self.assertEqual(res['planned'][0]['seed'], 77)
        self.assertEqual(res['planned'][0]['continuity'], 'off')
        self.assertEqual(res['planned'][2]['prompt_source'], 'prepared')
        self.assertEqual(res['planned'][3]['prompt_source'], 'clip')

        skipped = {(s['box'], s['target']['kind']): s for s in res['skipped']}
        self.assertEqual(skipped[('b1', 'last')]['reason'], 'disabled_continuous_last')
        self.assertEqual(skipped[('b1', 'last')]['successor_box'], 'b2')
        self.assertEqual(skipped[('b1', 'last')]['successor_clip'], 2)
        self.assertEqual(skipped[('b3', 'first')]['reason'], 'has_guide')
        self.assertEqual(skipped[('b4', 'first')]['reason'], 'imported_clip')

    def test_predecessor_rendered_skips_continuous_first_in_missing_but_allows_selected(self):
        self.context['native_status']['boxes'][0]['status'] = 'done'
        missing = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'batch-2', scope='missing', dry_run=True,
        )
        self.assertNotIn(('b2', 'first'), [(p['box'], p['target']['kind']) for p in missing['planned']])
        skipped = {(s['box'], s['target']['kind']): s for s in missing['skipped']}
        self.assertEqual(skipped[('b2', 'first')]['reason'], 'predecessor_rendered')
        self.assertEqual(skipped[('b2', 'first')]['predecessor_box'], 'b1')

        selected = self.jobs.start_still_batch(
            self.target,
            self.revision,
            self.recipe,
            'batch-2-sel',
            scope='selected',
            targets=[dict(box='b2', frame_target=dict(kind='first'))],
            dry_run=True,
        )
        self.assertEqual(len(selected['planned']), 1)
        self.assertEqual(selected['planned'][0]['box'], 'b2')

    def test_track_mode_gapless_adjacency_disables_continuous_last(self):
        self.context['timeline'] = dict(
            version=1,
            requires=['timeline-tracks-1'],
            tracks=[dict(id='v1', type='video', name='V1')],
            boxes=[
                dict(id='a', frames=48, cut=True, track='v1', start=0, prompt='A.'),
                dict(id='b', frames=48, cut=False, track='v1', start=48, prompt='B.'),
                dict(id='c', frames=48, cut=True, track='v1', start=120, prompt='C.'),
            ],
        )
        res = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'track-batch', scope='missing', dry_run=True,
        )
        planned = [(p['box'], p['target']['kind']) for p in res['planned']]
        self.assertEqual(planned, [('a', 'first'), ('b', 'first'), ('b', 'last'), ('c', 'first'), ('c', 'last')])
        skipped = {(s['box'], s['target']['kind']): s for s in res['skipped']}
        self.assertEqual(skipped[('a', 'last')]['reason'], 'disabled_continuous_last')

    def test_submit_passes_saved_prompts_is_idempotent_and_pollable(self):
        res = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'run-1', scope='missing', dry_run=False,
        )
        self.assertFalse(res['dry_run'])
        self.assertEqual(res['submitted_count'], 5)
        self.assertEqual(len(res['jobs']), 5)
        self.assertEqual(len(self._posts('/h3c/stills/prepare')), 5)
        self.assertEqual(len(self._posts('/prompt')), 5)

        # Manual & prepared prompts are passed; clip fallback omits prompt so host uses box.prompt directly.
        self.assertEqual(self.prepared_bodies[0]['prompt'], 'Manual hall opening.')
        self.assertEqual(self.prepared_bodies[0]['seed'], 77)
        self.assertEqual(self.prepared_bodies[0]['continuity'], 'off')
        self.assertNotIn('prompt', self.prepared_bodies[1])
        self.assertEqual(self.prepared_bodies[2]['prompt'], 'Prepared stairs entry still.')
        self.assertNotIn('prompt', self.prepared_bodies[3])

        # Idempotent retry returns retained job handles without extra prepares or submits.
        again = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'run-1', scope='missing', dry_run=False,
        )
        self.assertEqual(len(self._posts('/h3c/stills/prepare')), 5)
        self.assertEqual(len(self._posts('/prompt')), 5)
        self.assertEqual([j['job']['id'] for j in again['jobs']], [j['job']['id'] for j in res['jobs']])

        # Each returned job handle polls via /h3c/stills/result cleanly.
        status = self.jobs.status(JobHandle.model_validate(res['jobs'][0]['job']))
        self.assertEqual(status['state'], 'complete')
        self.assertTrue(status['result_available'])

        # Reusing the same request_key on different content fails before submitting anything.
        self.context['timeline']['boxes'][0]['previews'][0]['still_prompt'] = 'Changed.'
        with self.assertRaises(StudioError) as err:
            self.jobs.start_still_batch(
                self.target, self.revision, self.recipe, 'run-1', scope='missing', dry_run=False,
            )
        self.assertEqual(err.exception.code, 'idempotency_conflict')
        self.assertEqual(len(self._posts('/prompt')), 5)

    def test_prepare_failure_submits_zero_prompts(self):
        call_num = 0

        def fail_second(request):
            nonlocal call_num
            call_num += 1
            if call_num == 2:
                return 400, {'ok': False, 'error': 'Reference @image1 is not connected'}
            return self._prepare(request)

        self.host.routes[('POST', '/h3c/stills/prepare')] = fail_second
        with self.assertRaises(StudioError):
            self.jobs.start_still_batch(
                self.target, self.revision, self.recipe, 'fail-prep', scope='missing', dry_run=False,
            )
        self.assertEqual(self._posts('/prompt'), [])

    def test_mcp_tool_wrapper_accepts_typed_items_and_rejects_invalid_entries(self):
        planned = self.tools.h3_stills_generate_batch(
            self.target,
            self.revision,
            'mcp-plan',
            self.recipe,
            scope='selected',
            targets=[
                StillBatchItem(box='b1', frame_target={'kind': 'first'}, seed='900', continuity='off'),
                {'box': 'b2', 'frame_target': {'kind': 'last'}},
            ],
            dry_run=True,
        )
        self.assertTrue(planned['dry_run'])
        self.assertEqual(planned['total'], 2)
        self.assertEqual(planned['planned'][0]['seed'], 900)
        self.assertEqual(planned['planned'][0]['continuity'], 'off')

        submitted = self.tools.h3_stills_generate_batch(
            self.target,
            self.revision,
            'mcp-run',
            self.recipe,
            scope='missing',
            box_ids=['b2'],
            kinds=['first', 'last'],
            dry_run=False,
        )
        self.assertEqual(submitted['submitted_count'], 2)
        self.assertEqual(len(self._posts('/prompt')), 2)

        with self.assertRaises(StudioError) as err:
            self.tools.h3_stills_generate_batch(
                self.target,
                self.revision,
                'mcp-bad',
                self.recipe,
                scope='selected',
                targets=[{'box': 'b1', 'unknown_key': 1}],
                dry_run=True,
            )
        self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_loop_to_start_skips_last_target_in_linear_single_clip_and_tracks_mode(self):
        # 1. Multi-clip linear timeline: looped last clip skips 'last' with disabled_loop_last.
        self.context['timeline'] = dict(
            version=1,
            boxes=[
                dict(id='c1', frames=73, cut=True, prompt='Opening loop frame.'),
                dict(id='c2', frames=73, cut=True, prompt='Middle.', loop_to_start=True),  # stale non-last -> ignored
                dict(id='c3', frames=73, cut=True, prompt='Closing loop return.', loop_to_start=True),
            ],
        )
        res = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'loop-linear', scope='missing', dry_run=True,
        )
        planned = [(p['box'], p['target']['kind']) for p in res['planned']]
        self.assertIn(('c2', 'last'), planned)
        self.assertIn(('c3', 'first'), planned)
        self.assertNotIn(('c3', 'last'), planned)
        skipped = {(s['box'], s['target']['kind']): s for s in res['skipped']}
        self.assertEqual(skipped[('c3', 'last')]['reason'], 'disabled_loop_last')
        self.assertEqual(skipped[('c3', 'last')]['loop_source_box'], 'c1')
        self.assertEqual(skipped[('c3', 'last')]['loop_source_clip'], 1)

        # Even explicit scope='selected' skips disabled_loop_last.
        sel = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'loop-sel',
            scope='selected', targets=[dict(box='c3', frame_target=dict(kind='last'))], dry_run=True,
        )
        self.assertEqual(sel['planned'], [])
        self.assertEqual(sel['skipped'][0]['reason'], 'disabled_loop_last')

        # 2. 1-clip looped timeline: plans 'first', skips 'last' referencing self.
        self.context['timeline'] = dict(
            version=1,
            boxes=[dict(id='only', frames=73, cut=True, prompt='Solo loop.', loop_to_start=True)],
        )
        solo = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'loop-solo', scope='missing', dry_run=True,
        )
        self.assertEqual([(p['box'], p['target']['kind']) for p in solo['planned']], [('only', 'first')])
        self.assertEqual(solo['skipped'][0]['reason'], 'disabled_loop_last')
        self.assertEqual(solo['skipped'][0]['loop_source_box'], 'only')
        self.assertEqual(solo['skipped'][0]['loop_source_clip'], 1)

        # 3. Tracks mode: highest-priority clip covering frame 0 is loop_source, highest-priority clip at max_end skips last.
        self.context['timeline'] = dict(
            version=1,
            requires=['timeline-tracks-1'],
            tracks=[dict(id='v1', type='video', name='V1'), dict(id='v2', type='video', name='V2')],
            boxes=[
                dict(id='base1', track='v1', start=0, frames=73, cut=True, prompt='Base 1.'),
                dict(id='top0', track='v2', start=0, frames=39, cut=True, prompt='Top opening.'),
                dict(id='tail', track='v1', start=73, frames=73, cut=True, prompt='Tail.', loop_to_start=True),
            ],
        )
        tr = self.jobs.start_still_batch(
            self.target, self.revision, self.recipe, 'loop-tracks', scope='missing', dry_run=True,
        )
        skipped_tr = {(s['box'], s['target']['kind']): s for s in tr['skipped']}
        self.assertEqual(skipped_tr[('tail', 'last')]['reason'], 'disabled_loop_last')
        self.assertEqual(skipped_tr[('tail', 'last')]['loop_source_box'], 'top0')
        self.assertEqual(skipped_tr[('tail', 'last')]['loop_source_clip'], 2)
        self.assertTrue(_is_last_frame_disabled(self.context['timeline'], 2))
        self.assertFalse(_is_last_frame_disabled(self.context['timeline'], 0))


if __name__ == '__main__':
    unittest.main()
