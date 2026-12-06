import anyio
import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import JobHandle, StudioTools, Target
from h3c_mcp.transport import StudioClient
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

    def test_story_action_routes_cover_outline_expand_ripple_check_and_still_prompts(self):
        cases = [
            ('outline', '/h3c/story/outline', {'total_seconds': 12}),
            ('expand', '/h3c/story/expand', {'box_id': 'b1', 'force': True}),
            ('ripple', '/h3c/story/ripple', {'from_box_id': 'b1', 'all_later': True}),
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
                if action == 'ripple':
                    self.assertTrue(posted['all_later'])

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
