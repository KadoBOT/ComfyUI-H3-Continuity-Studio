import anyio
import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import JobHandle, StudioTools, Target
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class StoryJobsTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = StudioClient(self.host.url, roots=[Path(self.temp.name)])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, Path(self.temp.name))
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.rev = dict(project=1, snapshot=1)
        self.context = dict(
            name='native',
            project_id='p1',
            timeline={'version': 1, 'boxes': []},
            settings={},
            story_settings={},
            workflow={'ui': {'nodes': []}, 'api': {}},
            prompt={},
            fields={},
            timeline_node='2',
        )
        self.host.routes[('POST', '/h3c/agent/projects/context')] = (200, self.context)

    def route(self, method, path, result=None):
        self.host.routes[(method, path)] = (200, result or {'ok': True})

    def test_late_story_result_is_proposal_until_explicit_save(self):
        self.route('POST', '/h3c/story/outline', {'ok': True, 'job': 'writer-one', 'kind': 'outline'})
        result = self.tools.h3_story_run('outline', self.target, self.rev, 'outline-once', total_seconds=10)
        self.context['timeline']['newer_edit'] = True
        self.route('GET', '/h3c/story/job?id=writer-one', {'id': 'writer-one', 'state': 'done', 'result': {'timeline': {'boxes': []}}})
        status = anyio.run(lambda: self.tools.h3_job_status(JobHandle.model_validate(result['job']), wait_seconds=0))
        self.assertTrue(status['result_available'])
        self.assertTrue(self.context['timeline']['newer_edit'])
        self.assertFalse(any(r['path'].endswith('/save') for r in self.host.requests))
        self.assertEqual(status['data']['result']['result']['timeline'], {'boxes': []})

    def test_lost_story_start_requires_positive_attribution_not_another_job(self):
        self.host.routes[('POST', '/h3c/story/outline')] = lambda request: None
        result = self.tools.h3_story_run('outline', self.target, self.rev, 'lost')
        self.route('GET', '/h3c/story/job?request_id=' + result['job']['id'], {'id': 'unrelated', 'state': 'done', 'request_id': 'other'})
        anyio.run(lambda: self.tools.h3_job_status(JobHandle.model_validate(result['job']), wait_seconds=0))
        again = self.tools.h3_story_run('outline', self.target, self.rev, 'lost')
        self.assertEqual(again['state'], 'needs_reconciliation')
        self.assertEqual(sum(r['path'] == '/h3c/story/outline' for r in self.host.requests), 1)

    def test_story_action_routes_cover_outline_expand_ripple_write_cast_check_and_still_prompts(self):
        cases = [
            ('outline', '/h3c/story/outline', {
                'total_seconds': 30, 'pacing': 'balanced', 'clip_count': 6,
                'replace_existing': True, 'update_cast': True,
            }),
            ('expand', '/h3c/story/expand', {
                'box_id': 'b1', 'force': True, 'instruction': 'Add the biomech monster to Cast',
                'update_premise': False, 'update_cast': True, 'advanced': True,
            }),
            ('ripple', '/h3c/story/ripple', {
                'from_box_id': 'b1', 'all_later': True, 'advanced': True, 'update_cast': True,
            }),
            ('write', '/h3c/story/write', {
                'total_seconds': 45, 'pacing': 'slow', 'clip_count': 8,
                'scope': 'full', 'replace_existing': True, 'advanced': True, 'update_cast': True,
            }),
            ('cast', '/h3c/story/cast', {
                'instruction': 'Extract monster and flooded hall', 'mode': 'extract', 'bind_clips': True,
            }),
            ('check', '/h3c/story/check', {'boxes': ['b1']}),
            ('still_prompts', '/h3c/still-prompts/prepare', {'instructions': 'keep style'}),
        ]
        for action, path, kwargs in cases:
            with self.subTest(action=action):
                self.route('POST', path, {'ok': True, 'job': 'job-' + action})
                res = self.tools.h3_story_run(action, self.target, self.rev, 'key-' + action, **kwargs)
                self.assertEqual(res['state'], 'accepted')
                posted = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == path))
                self.assertEqual(posted['request_id'], res['job']['id'])
                self.assertNotIn('story', posted)
                for key, expected in kwargs.items():
                    self.assertEqual(posted[key], expected)

    def test_story_write_propagates_context_frames_and_accepts_job_id_response(self):
        self.context['settings'] = {'context_frames': 39}
        self.route('POST', '/h3c/story/write', {'job_id': 'write-job-1', 'status': 'running'})
        res = self.tools.h3_story_run(
            'write', self.target, self.rev, 'write-with-ctx',
            total_seconds=60, scope='empty_prompts', pacing='fast',
        )
        self.assertEqual(res['state'], 'accepted')
        self.assertEqual(res['data']['remote_id'], 'write-job-1')
        posted = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == '/h3c/story/write'))
        self.assertEqual(posted['context_frames'], 39)
        self.assertEqual(posted['scope'], 'empty_prompts')
        self.assertEqual(posted['pacing'], 'fast')

    def test_story_outline_and_write_do_not_forward_unsupported_params(self):
        self.route('POST', '/h3c/story/outline', {'ok': True, 'job': 'job-outline-clean'})
        self.tools.h3_story_run(
            'outline', self.target, self.rev, 'outline-no-dead-params',
            total_seconds=20, instruction='ignored', advanced=True,
        )
        outline_posted = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == '/h3c/story/outline'))
        self.assertEqual(outline_posted['total_seconds'], 20)
        self.assertNotIn('instruction', outline_posted)
        self.assertNotIn('advanced', outline_posted)

        self.route('POST', '/h3c/story/write', {'ok': True, 'job': 'job-write-clean'})
        self.tools.h3_story_run(
            'write', self.target, self.rev, 'write-no-dead-params',
            total_seconds=30, instruction='ignored', advanced=True,
        )
        write_posted = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == '/h3c/story/write'))
        self.assertEqual(write_posted['total_seconds'], 30)
        self.assertTrue(write_posted['advanced'])
        self.assertNotIn('instruction', write_posted)

    def test_story_outline_and_write_preserve_tristate_replace_existing(self):
        for action, path in (('outline', '/h3c/story/outline'), ('write', '/h3c/story/write')):
            self.route('POST', path, {'ok': True, 'job': f'job-{action}-tri'})

            # Omitted / None (auto) must omit replace_existing from the HTTP payload
            self.tools.h3_story_run(
                action, self.target, self.rev, f'{action}-auto-default',
                total_seconds=15,
            )
            posted_default = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == path))
            self.assertNotIn('replace_existing', posted_default)

            self.tools.h3_story_run(
                action, self.target, self.rev, f'{action}-auto-explicit-none',
                total_seconds=15, replace_existing=None,
            )
            posted_none = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == path))
            self.assertNotIn('replace_existing', posted_none)

            # Explicit True and False must be forwarded intact
            self.tools.h3_story_run(
                action, self.target, self.rev, f'{action}-replace-true',
                total_seconds=15, replace_existing=True,
            )
            posted_true = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == path))
            self.assertIs(posted_true['replace_existing'], True)

            self.tools.h3_story_run(
                action, self.target, self.rev, f'{action}-keep-false',
                total_seconds=15, replace_existing=False,
            )
            posted_false = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == path))
            self.assertIs(posted_false['replace_existing'], False)

    def test_story_ripple_allows_all_unexpanded_without_from_box_id_and_validates_args(self):
        self.route('POST', '/h3c/story/ripple', {'ok': True, 'job': 'job-unexpanded'})
        res = self.tools.h3_story_run(
            'ripple', self.target, self.rev, 'ripple-unexpanded',
            all_unexpanded=True, update_cast=False,
        )
        self.assertEqual(res['state'], 'accepted')
        posted = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == '/h3c/story/ripple'))
        self.assertNotIn('from_box_id', posted)
        self.assertTrue(posted['all_unexpanded'])
        self.assertFalse(posted['update_cast'])

        with self.assertRaises(StudioError) as err:
            self.tools.h3_story_run('ripple', self.target, self.rev, 'ripple-bad')
        self.assertEqual(err.exception.code, 'invalid_arguments')

        with self.assertRaises(StudioError) as err2:
            self.tools.h3_story_run('write', self.target, self.rev, 'write-neg', total_seconds=-5)
        self.assertEqual(err2.exception.code, 'invalid_arguments')

        with self.assertRaises(StudioError) as err3:
            self.tools.h3_story_run('outline', self.target, self.rev, 'outline-neg', clip_count=-1)
        self.assertEqual(err3.exception.code, 'invalid_arguments')

    def test_story_bible_update_forwards_links_and_assign_delta(self):
        bible = {'entities': [{'id': 'e1', 'kind': 'character', 'name': 'Mara', 'pictures': [], 'description': 'Runner', 'looks': []}], 'next': 2}
        links = {'b1': {'<Subject 1>': 'e1', '<Subject 2>': None, '<Subject 3>': 'new'}}
        self.route('POST', '/h3c/timeline/bible', {'ok': True, 'bible': bible, 'casts': {'b1': {'<Subject 1>': 'e1'}}})
        res = self.tools.h3_story_bible_update('apply', self.target, self.rev, bible=bible, links=links)
        self.assertTrue(res['ok'])
        posted = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == '/h3c/timeline/bible'))
        self.assertEqual(posted['action'], 'apply')
        self.assertEqual(posted['bible'], bible)
        self.assertEqual(posted['links'], links)

        with self.assertRaises(StudioError) as err:
            self.tools.h3_story_bible_update('apply', self.target, self.rev)
        self.assertEqual(err.exception.code, 'invalid_arguments')

        self.route('POST', '/h3c/timeline/bible', {
            'ok': True, 'prompts': {'b1': 'subject_definitions:\n<Subject 1> is Mara.'},
            'casts': {'b1': {'<Subject 1>': 'e1'}}, 'schedules': {'b1': {'entities': ['e1'], 'place': None}},
            'subject': '<Subject 1>', 'changed': True,
        })
        assigned = self.tools.h3_story_bible_update('assign', self.target, self.rev, box='b1', entity='e1')
        self.assertTrue(assigned['changed'])
        self.assertEqual(assigned['subject'], '<Subject 1>')

    def test_story_settings_update_supports_thinking_efforts_and_chunk_media_modes(self):
        for thinking in ('off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', True, False):
            with self.subTest(thinking=thinking):
                self.route('POST', '/h3c/story/settings', {'ok': True, 'settings': {'thinking': thinking}})
                res = self.tools.h3_story_settings_update(thinking=thinking)
                self.assertTrue(res['ok'])
                sent = json.loads(self.host.requests[-1]['body'])
                self.assertEqual(sent['thinking'], thinking)

        for mode in ('auto', 'video_audio', 'video', 'keyframes'):
            with self.subTest(chunk_media_mode=mode):
                self.route('POST', '/h3c/story/settings', {'ok': True, 'settings': {'chunk_media_mode': mode}})
                res = self.tools.h3_story_settings_update(chunk_media_mode=mode, target=self.target)
                self.assertTrue(res['ok'])
                sent = json.loads(self.host.requests[-1]['body'])
                self.assertEqual(sent['chunk_media_mode'], mode)
                self.assertEqual(sent['project_id'], 'p1')

    def test_recovery_adopts_only_matching_request_and_supports_cancel(self):
        self.host.routes[('POST', '/h3c/story/expand')] = lambda request: None
        result = self.tools.h3_story_run('expand', self.target, self.rev, 'recover', box_id='b1')
        req_id = result['job']['id']
        self.route('GET', '/h3c/story/job?request_id=' + req_id, {
            'id': 'recovered', 'state': 'done', 'request_id': req_id, 'result': {'prompt': 'proposal'},
        })
        status = anyio.run(lambda: self.tools.h3_job_status(JobHandle.model_validate(result['job']), wait_seconds=0))
        self.assertTrue(status['result_available'])
        self.assertEqual(status['state'], 'done')
        self.route('POST', '/h3c/story/cancel', {'ok': True})
        self.tools.h3_cancel_job(JobHandle.model_validate(result['job']))
        cancel_body = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(cancel_body, {'job': 'recovered'})

    def test_story_draft_chunk_edit_and_bridge_and_prompt_assist(self):
        self.route('POST', '/h3c/story/chunk-edit', {'ok': True, 'prompt': 'patched prompt'})
        chunk = self.tools.h3_story_draft('chunk_edit', self.target, self.rev, instruction='add rain', box_id='b1', in_frame=0, out_frame=17)
        self.assertEqual(chunk['prompt'], 'patched prompt')

        self.route('POST', '/h3c/story/bridge-draft', {'ok': True, 'prompt': 'bridge prompt'})
        bridge = self.tools.h3_story_draft('bridge', self.target, self.rev, before_box_id='b1', after_box_id='b2', bridge_frames=29)
        self.assertEqual(bridge['prompt'], 'bridge prompt')

        self.route('POST', '/h3c/prompt/field-assist', {'ok': True, 'value': 'Warm amber backlight'})
        field = self.tools.h3_prompt_assist('field', 'generate', style='detailed', field_key='lighting')
        self.assertEqual(field['value'], 'Warm amber backlight')

        self.route('POST', '/h3c/prompt/block-assist', {'ok': True, 'fields': {'lighting': 'Soft dusk'}})
        block = self.tools.h3_prompt_assist('block', 'enhance', style='elaborate', block_key='shot', scope='shot', shot_number=1)
        self.assertEqual(block['fields']['lighting'], 'Soft dusk')

    def test_story_status_gates_receipt_writes_on_state_changes(self):
        self.route('POST', '/h3c/story/outline', {'ok': True, 'job': 'writer-dirty', 'kind': 'outline'})
        result = self.tools.h3_story_run('outline', self.target, self.rev, 'story-dirty-gate', total_seconds=10)
        handle = JobHandle.model_validate(result['job'])

        store = self.tools.jobs.store
        writes = 0
        orig_write = store.write

        def counted_write(key, value):
            nonlocal writes
            writes += 1
            return orig_write(key, value)

        store.write = counted_write
        try:
            # accepted -> running writes once.
            self.route('GET', '/h3c/story/job?id=writer-dirty', {'id': 'writer-dirty', 'state': 'running'})
            self.assertEqual(self.tools.jobs.status(handle)['state'], 'running')
            self.assertEqual(writes, 1)

            # Unchanged running polls trigger zero writes.
            self.assertEqual(self.tools.jobs.status(handle)['state'], 'running')
            self.assertEqual(self.tools.jobs.status(handle)['state'], 'running')
            self.assertEqual(writes, 1)

            # Transition to done writes once.
            self.route('GET', '/h3c/story/job?id=writer-dirty', {'id': 'writer-dirty', 'state': 'done', 'result': {'ok': True}})
            done = self.tools.jobs.status(handle)
            self.assertEqual(done['state'], 'done')
            self.assertTrue(done['result_available'])
            self.assertEqual(writes, 2)

            # Subsequent terminal polls trigger zero writes.
            self.assertEqual(self.tools.jobs.status(handle)['state'], 'done')
            self.assertEqual(writes, 2)
        finally:
            store.write = orig_write
