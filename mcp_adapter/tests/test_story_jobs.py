import json
from tests.test_domain_tools import DomainTest
from h3c_mcp.tools import JobHandle


class StoryJobsTest(DomainTest):
    def test_late_story_result_is_proposal_until_explicit_save(self):
        self.route('POST', '/h3c/story/outline', {'ok': True, 'job': 'writer-one', 'kind': 'outline'})
        result = self.tools.h3_story('outline', self.target, '{"total_seconds":10}', self.rev, 'outline-once')
        self.context['timeline']['newer_edit'] = True
        self.route('GET', '/h3c/story/job?id=writer-one', {'id': 'writer-one', 'state': 'done', 'result': {'timeline': {'boxes': []}}})
        status = self.tools.h3_job_status(JobHandle.model_validate(result['job']))
        self.assertTrue(status['result_available'])
        self.assertTrue(self.context['timeline']['newer_edit'])
        self.assertFalse(any(r['path'].endswith('/save') for r in self.host.requests))
        self.assertEqual(json.loads(status['data_json'])['result']['result']['timeline'], {'boxes': []})

    def test_lost_story_start_requires_positive_attribution_not_another_job(self):
        self.host.routes[('POST', '/h3c/story/outline')] = lambda request: None
        result = self.tools.h3_story('outline', self.target, '{}', self.rev, 'lost')
        self.route('GET', '/h3c/story/job?request_id=' + result['job']['id'], {'id': 'unrelated', 'state': 'done', 'request_id': 'other'})
        self.tools.h3_job_status(JobHandle.model_validate(result['job']))
        again = self.tools.h3_story('outline', self.target, '{}', self.rev, 'lost')
        self.assertEqual(again['state'], 'needs_reconciliation')
        self.assertEqual(sum(r['path'] == '/h3c/story/outline' for r in self.host.requests), 1)

    def test_story_action_routes_cover_outline_expand_ripple_check_and_still_prompts(self):
        cases = [
            ('outline', '/h3c/story/outline', {'total_seconds': 12}),
            ('expand', '/h3c/story/expand', {'box_id': 'b1'}),
            ('ripple', '/h3c/story/ripple', {'from_box_id': 'b1'}),
            ('check', '/h3c/story/check', {'boxes': ['b1']}),
            ('still_prompts', '/h3c/still-prompts/prepare', {}),
        ]
        for action, path, payload in cases:
            with self.subTest(action=action):
                self.route('POST', path, {'ok': True, 'job': 'job-' + action})
                res = self.tools.h3_story(action, self.target, json.dumps(payload), self.rev, 'key-' + action)
                self.assertEqual(res['state'], 'accepted')
                posted = json.loads(next(r['body'] for r in reversed(self.host.requests) if r['path'] == path))
                self.assertEqual(posted['request_id'], res['job']['id'])
                self.assertNotIn('story', posted)

    def test_recovery_adopts_only_matching_request_and_supports_cancel(self):
        self.host.routes[('POST', '/h3c/story/expand')] = lambda request: None
        result = self.tools.h3_story('expand', self.target, '{"box_id":"b1"}', self.rev, 'recover')
        req_id = result['job']['id']
        self.route('GET', '/h3c/story/job?request_id=' + req_id, {
            'id': 'recovered', 'state': 'done', 'request_id': req_id, 'result': {'prompt': 'proposal'},
        })
        status = self.tools.h3_job_status(JobHandle.model_validate(result['job']))
        self.assertTrue(status['result_available'])
        self.assertEqual(status['state'], 'done')
        self.route('POST', '/h3c/story/cancel', {'ok': True})
        self.tools.h3_cancel_job(JobHandle.model_validate(result['job']))
        cancel_body = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(cancel_body, {'job': 'recovered'})
