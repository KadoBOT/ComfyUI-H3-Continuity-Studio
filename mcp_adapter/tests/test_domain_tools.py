import json
import tempfile
import unittest
from pathlib import Path
from pydantic import ValidationError

from h3c_mcp.tools import StudioTools, Target
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class DomainTest(unittest.TestCase):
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

    def test_native_target_uses_project_id_and_rejects_story_node(self):
        self.assertEqual(self.target.wire(), {'kind': 'native', 'project_id': 'p1', 'timeline_node': '2'})
        self.assertFalse(hasattr(self.target, 'story_node'))
        with self.assertRaises(ValidationError):
            Target(kind='native', project_id='p1', timeline_node='2', story_node='1')

    def test_all_nonexecuting_domain_routes_are_fixed(self):
        cases = [
            ('h3_story', 'templates', 'GET', '/h3c/story/templates', {}),
            ('h3_story', 'settings', 'GET', '/h3c/story/settings?project_id=p1&timeline_id=2', {}),
            ('h3_story', 'settings', 'POST', '/h3c/story/settings', {'model': 'gpt-4.1', 'preferred_backend': 'http'}),
            ('h3_story', 'bible', 'POST', '/h3c/timeline/bible', {'action': 'status'}),
            ('h3_story', 'bible', 'POST', '/h3c/timeline/bible', {'action': 'apply', 'bible': {'entities': []}}),
            ('h3_story', 'bible', 'POST', '/h3c/timeline/bible', {'action': 'assign', 'box': 'a', 'entity': 'e1'}),
            ('h3_stills', 'sources', 'POST', '/h3c/stills/sources', {'box': 'a'}),
            ('h3_stills', 'pin', 'POST', '/h3c/stills/pin', {'file': {}}),
            ('h3_stills', 'reference_catalog', 'POST', '/h3c/reference-assets/catalog', {}),
            ('h3_stills', 'reference_approve', 'POST', '/h3c/reference-assets/approve', {'asset_key': 'x', 'candidate_id': 'c', 'approval_revision': 0}),
            ('h3_stills', 'prompt_instructions', 'POST', '/h3c/still-prompts/instructions', {}),
            ('h3_takes', 'list', 'POST', '/h3c/timeline/takes', {'box': 'a'}),
            ('h3_takes', 'use', 'POST', '/h3c/timeline/takes/use', {'take': 'takes/x'}),
            ('h3_takes', 'rate', 'POST', '/h3c/timeline/takes/rate', {'created': '2026-11-08T10:00:00', 'rating': 2, 'tag': 'keeper'}),
            ('h3_takes', 'delete_preview', 'POST', '/h3c/timeline/takes/delete', {'scope': 'other', 'box': 'a', 'apply': True}),
            ('h3_takes', 'delete_apply', 'POST', '/h3c/timeline/takes/delete', {'scope': 'take', 'take': 'takes/x'}),
            ('h3_library', 'list', 'GET', '/h3c/projects', {}),
            ('h3_library', 'load', 'GET', '/h3c/projects/p1', {'id': 'p1'}),
            ('h3_library', 'delete', 'DELETE', '/h3c/projects/p1', {'id': 'p1'}),
            ('h3_library', 'checkpoint', 'POST', '/h3c/projects/p1/checkpoints', {'name': 'Named'}),
            ('h3_library', 'restore', 'POST', '/h3c/projects/p1/checkpoints/cp1/restore', {'checkpoint_id': 'cp1'}),
            ('h3_library', 'export_json', 'GET', '/h3c/projects/p1/export', {'id': 'p1'}),
            ('h3_inspect', 'status', 'POST', '/h3c/timeline/status', {}),
            ('h3_inspect', 'regeneration', 'POST', '/h3c/timeline/regeneration', {'box': 'a'}),
            ('h3_inspect', 'audio', 'POST', '/h3c/audio/info', {'file': {}}),
            ('h3_inspect', 'image_description', 'POST', '/h3c/images/description', {'action': 'read', 'file': {}}),
            ('h3_inspect', 'refmods', 'GET', '/h3c/refmods', {}),
            ('h3_inspect', 'nodes', 'GET', '/object_info', {}),
        ]
        for tool, action, method, path, arguments in cases:
            with self.subTest(tool=tool, action=action, method=method):
                self.route(method, path)
                result = getattr(self.tools, tool)(action, self.target, json.dumps(arguments), self.rev)
                self.assertIn('data_json', result)
                self.assertTrue(any(r['method'] == method and r['path'] == path for r in self.host.requests))
                if action == 'delete_preview':
                    self.assertFalse(json.loads(self.host.requests[-1]['body'])['apply'])
                if tool == 'h3_story' and action == 'settings' and method == 'POST':
                    sent = json.loads(self.host.requests[-1]['body'])
                    self.assertEqual(sent['project_id'], 'p1')
                    self.assertEqual(sent['timeline_id'], '2')

    def test_retired_story_bible_and_library_actions_are_rejected(self):
        for retired_story in ('write', 'rewrite', 'feedback', 'hosts', 'taken'):
            with self.subTest(retired_story=retired_story), self.assertRaises(StudioError):
                self.tools.h3_story(retired_story, self.target, '{}', self.rev, 'k-' + retired_story)
        for retired_bible in ('build', 'link', 'recompile'):
            with self.subTest(retired_bible=retired_bible), self.assertRaises(StudioError):
                self.tools.h3_story('bible', self.target, json.dumps({'action': retired_bible}), self.rev)
        for retired_lib in ('rename', 'generation_start', 'generation_history', 'generation_export', 'generation_preflight', 'generation_import'):
            with self.subTest(retired_lib=retired_lib), self.assertRaises(StudioError):
                self.tools.h3_library(retired_lib, self.target, '{}', self.rev)

    def test_duplicate_and_import_json_return_new_native_target(self):
        dup = {'project': {'id': 'p2', 'title': 'Copy', 'sequence': 'native_copy', 'timeline': {'version': 1, 'boxes': []}}}
        self.route('POST', '/h3c/projects/p1/duplicate', dup)
        result = self.tools.h3_library('duplicate', self.target, json.dumps({'title': 'Copy'}), self.rev)
        body = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(body, {'title': 'Copy'})
        self.assertEqual(result['target'], {'kind': 'native', 'project_id': 'p2', 'timeline_node': '2'})
        self.assertEqual(json.loads(result['data_json']), dup)
        with self.assertRaisesRegex(StudioError, 'argument'):
            self.tools.h3_library('duplicate', self.target, '{"name":"Copy"}', self.rev)

        imported = {'project': {'id': 'p3', 'title': 'Imported', 'sequence': 'native_import', 'timeline': {'version': 1, 'boxes': []}}}
        self.route('POST', '/h3c/projects/import', imported)
        archive = {'format': 'h3c-project-json', 'version': 1, 'metadata': {'title': 'Imported'}, 'timeline': {'version': 1, 'boxes': []}}
        imp_result = self.tools.h3_library('import_json', self.target, json.dumps({'archive': archive}), self.rev)
        self.assertEqual(json.loads(self.host.requests[-1]['body']), archive)
        self.assertEqual(imp_result['target'], {'kind': 'native', 'project_id': 'p3', 'timeline_node': '2'})
        self.assertEqual(json.loads(imp_result['data_json']), imported)

    def test_prompt_fields_read_a_given_prompt_or_a_saved_box(self):
        self.route('POST', '/h3c/prompts/fields', {'summary': {'shots': 1}})
        tags = [{'tag': '<Picture 1>', 'name': 'image1'}]
        self.tools.h3_inspect('prompt_fields', self.target, json.dumps({'prompt': '[Shot 1] A.', 'tags': tags}))
        self.assertEqual(json.loads(self.host.requests[-1]['body']), {'prompt': '[Shot 1] A.', 'tags': tags})
        self.assertFalse(any(r['path'] == '/h3c/agent/projects/context' for r in self.host.requests))
        result = self.tools.h3_inspect('prompt_fields', self.target, '{"box":"a","layer":"v2"}', self.rev)
        body = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(body, {'timeline': '{"version":1,"boxes":[]}', 'box': 'a', 'layer': 'v2'})
        self.assertEqual(json.loads(result['data_json']), {'summary': {'shots': 1}})
        with self.assertRaisesRegex(StudioError, 'prompt'):
            self.tools.h3_inspect('prompt_fields', self.target, '{"box":"a","name":"x"}', self.rev)

    def test_managed_take_cleanup_cannot_use_native_route(self):
        target = Target(kind='managed', id='p')
        for action in ('delete_preview', 'delete_apply', 'rate'):
            with self.assertRaises(StudioError):
                self.tools.h3_takes(action, target, '{}', {'project': 1})
        self.assertEqual(self.host.requests, [])

    def test_managed_status_and_immutable_media_are_returned(self):
        self.route('GET', '/h3c/api/v1/projects/p', {'id': 'p', 'revision': 1, 'timeline': {}, 'status': {'full_video': {'id': 'artifact'}}})
        view = self.tools.h3_inspect('status', Target(kind='managed', id='p'))
        self.assertEqual(json.loads(view['status_json'])['full_video']['id'], 'artifact')

    def test_context_identity_cannot_be_overridden(self):
        with self.assertRaises(StudioError):
            self.tools.h3_takes('list', self.target, '{"name":"api_other"}', self.rev)
        with self.assertRaises(StudioError):
            self.tools.h3_stills('replacement_generate', self.target, '{}', self.rev)
        for bad_args in (
            '{"project_id":"other"}',
            '{"sequence":"other"}',
            '{"snapshot":{"1":{"class_type":"Injected","inputs":{}}}}',
            '{"story":"1"}',
        ):
            with self.subTest(bad_args=bad_args), self.assertRaises(StudioError) as ctx:
                self.tools.h3_story('outline', self.target, bad_args, self.rev, 'key-' + bad_args[:12])
            self.assertEqual(ctx.exception.code, 'invalid_arguments')
        self.assertEqual(self.host.requests, [])

    def test_rating_requires_created_identity_instead_of_take_path(self):
        with self.assertRaisesRegex(StudioError, 'created'):
            self.tools.h3_takes('rate', self.target, '{"take":"takes/x","rating":2}', self.rev)
        self.assertEqual(self.host.requests, [])
