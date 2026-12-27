import anyio
import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import JobHandle, StudioTools, Target
from h3c_mcp.transport import StudioClient
from tests.support import FixtureStudio


class StillJobsTest(unittest.TestCase):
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

    def test_prepare_is_not_generation_and_completed_candidate_is_not_applied(self):
        prepared = dict(ok=True, prompt_id='owned', prompt={'h3c_still_output': {'class_type': 'SaveImage', 'inputs': {}}},
                        outputs=['h3c_still_output'], provenance={'request_id': 'request', 'prompt': 'keep manual'})
        self.route('POST', '/h3c/stills/prepare', prepared)
        self.tools.h3_stills_prepare(self.target, self.rev, box='a', recipe={'version': 2}, options={'prompt': 'ignored'})
        sent_prepare = json.loads(self.host.requests[-1]['body'])
        self.assertNotIn('prompt', sent_prepare)
        self.assertFalse(any(r['path'] == '/prompt' for r in self.host.requests))

        self.host.routes[('POST', '/prompt')] = lambda request: (200, {'prompt_id': json.loads(request['body'])['prompt_id']})
        result = self.tools.h3_stills_generate(self.target, self.rev, request_key='still-one', box='a', recipe={'version': 2}, seed='18446744073709551615')
        posted = next(json.loads(r['body']) for r in self.host.requests if r['path'] == '/prompt')
        self.assertEqual(posted['extra_data']['h3c_still']['provenance']['prompt'], 'keep manual')

        self.route('POST', '/h3c/stills/result', {'ok': True, 'state': 'complete', 'images': [{'file': {'filename': 'x'}}]})
        status = anyio.run(lambda: self.tools.h3_job_status(JobHandle.model_validate(result['job']), wait_seconds=0))
        self.assertTrue(status['result_available'])
        self.assertFalse(any(r['path'].endswith('/save') for r in self.host.requests))

        self.tools.h3_stills_generate(self.target, self.rev, request_key='still-one', box='a', recipe={'version': 2}, seed='18446744073709551615')
        self.assertEqual(sum(r['path'] == '/prompt' for r in self.host.requests), 1)

    def test_reference_generate_has_its_own_prepare_and_result(self):
        self.route('POST', '/h3c/reference-assets/prepare', dict(ok=True, prompt_id='owned', prompt={}, outputs=['h3c_still_output'], provenance={}))
        self.host.routes[('POST', '/prompt')] = lambda request: (200, {'prompt_id': json.loads(request['body'])['prompt_id']})
        result = self.tools.h3_references_generate(
            self.target, self.rev, request_key='cast-one',
            asset_key='cast', input_fingerprint='fp1', prompt='portrait', recipe={'version': 2},
        )
        self.route('POST', '/h3c/reference-assets/result', {'ok': True, 'state': 'complete', 'images': []})
        status = anyio.run(lambda: self.tools.h3_job_status(JobHandle.model_validate(result['job']), wait_seconds=0))
        self.assertTrue(status['result_available'])

    def test_still_and_reference_status_skip_write_when_unchanged(self):
        for kind, prep_path, res_path, start_fn in (
            (
                'still',
                '/h3c/stills/prepare',
                '/h3c/stills/result',
                lambda key: self.tools.h3_stills_generate(self.target, self.rev, request_key=key, box='a', recipe={'version': 2}),
            ),
            (
                'reference',
                '/h3c/reference-assets/prepare',
                '/h3c/reference-assets/result',
                lambda key: self.tools.h3_references_generate(
                    self.target, self.rev, request_key=key, asset_key='cast',
                    input_fingerprint='fp1', prompt='portrait', recipe={'version': 2},
                ),
            ),
        ):
            with self.subTest(kind=kind):
                self.route('POST', prep_path, dict(ok=True, prompt_id=f'owned-{kind}', prompt={}, outputs=['h3c_still_output'], provenance={}))
                self.host.routes[('POST', '/prompt')] = lambda request: (200, {'prompt_id': json.loads(request['body'])['prompt_id']})
                result = start_fn(f'dirty-gate-{kind}')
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
                    # First active poll transitions accepted -> running (1 write).
                    self.route('POST', res_path, {'ok': True, 'state': 'running'})
                    s1 = self.tools.jobs.status(handle)
                    self.assertEqual(s1['state'], 'running')
                    self.assertEqual(writes, 1)

                    # Repeated unchanged active polls trigger zero writes.
                    s2 = self.tools.jobs.status(handle)
                    s3 = self.tools.jobs.status(handle)
                    self.assertEqual(s2['state'], 'running')
                    self.assertEqual(s3['state'], 'running')
                    self.assertEqual(writes, 1)

                    # Terminal transition writes once.
                    self.route('POST', res_path, {'ok': True, 'state': 'complete', 'images': []})
                    s4 = self.tools.jobs.status(handle)
                    self.assertEqual(s4['state'], 'complete')
                    self.assertEqual(writes, 2)

                    # Terminal replay triggers zero writes.
                    s5 = self.tools.jobs.status(handle)
                    self.assertEqual(s5['state'], 'complete')
                    self.assertEqual(writes, 2)
                finally:
                    store.write = orig_write
