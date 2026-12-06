import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from h3_continuity.agent_api import resources
except ImportError:
    resources = None


class AgentResourcesTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(resources, 'The host must provide its agent resource catalog')

    def test_manifest_matches_original_skill_bytes(self):
        catalog = resources.catalog()
        self.assertEqual(catalog['agent_api_version'], 1)
        self.assertGreaterEqual(len(catalog['skills']), 8)
        self.assertEqual(catalog['skills'][0]['frontmatter']['name'], 'h3-continuity-video')
        self.assertIn('h3-continuity-editing', [s['frontmatter']['name'] for s in catalog['skills']])
        for skill in catalog['skills']:
            for entry in skill['resources']:
                raw, mime = resources.read(entry['uri'], entry['digest'])
                self.assertEqual(entry['size'], len(raw))
                self.assertEqual(entry['digest'], 'sha256:' + hashlib.sha256(raw).hexdigest())
                self.assertTrue(mime)

    def test_expanded_doc_guides_are_cataloged_and_readable(self):
        catalog = resources.catalog()
        by_uri = {entry['uri']: entry for entry in catalog['resources']}
        expected_docs = (
            'TIMELINE-API.md', 'EXTERNAL-TIMELINE.md', 'TIMELINE-TEXT.md', 'TIMELINE-AUDIO.md',
            'TIMELINE-REFERENCES.md', 'H3-TRANSITIONS.md', 'STORY-TEMPLATES.md', 'MCP.md',
            'TIMELINE-VIDEO-LAYERS.md', 'TIMELINE-FULL-VIDEO.md', 'TIMELINE-LONG-EDITS.md',
            'TIMELINE-PICTURES.md', 'TIMELINE-TAKES.md', 'TIMELINE-BRIDGES.md',
            'STORY-BIBLE.md', 'CONTINUITY-CHECK.md', 'H3-PROMPT-WRITING.md',
        )
        for name in expected_docs:
            uri = f'h3c://docs/{name}'
            self.assertIn(uri, by_uri, f'Missing allowlisted guide resource: {uri}')
            entry = by_uri[uri]
            raw, mime = resources.read(uri, entry['digest'])
            self.assertEqual(raw, (resources.ROOT / 'docs' / name).read_bytes())
            self.assertEqual(entry['size'], len(raw))
            self.assertGreater(len(raw), 0)
            self.assertTrue(mime)

    def test_crlf_frontmatter_and_supporting_files_keep_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / 'skills' / 'sample'
            (skill / 'references').mkdir(parents=True)
            raw = b'---\r\nname: sample\r\ndescription: Example\r\nmetadata:\r\n  version: 2\r\n---\r\nBody\r\n'
            (skill / 'SKILL.md').write_bytes(raw)
            (skill / 'references' / 'guide.md').write_bytes(b'reference\r\n')
            with mock.patch.object(resources, 'ROOT', root):
                entry = resources.catalog()['skills'][0]
                self.assertEqual(entry['frontmatter']['metadata'], {'version': 2})
                self.assertEqual(len(entry['resources']), 2)
                self.assertEqual(resources.read(entry['uri'])[0], raw)

    def test_changed_digest_is_a_conflict(self):
        entry = resources.catalog()['skills'][0]['resources'][0]
        with self.assertRaisesRegex(ValueError, 'changed'):
            resources.read(entry['uri'], 'sha256:' + '0' * 64)

    def test_unknown_and_traversal_uris_are_rejected(self):
        for uri in ('file:///etc/passwd', 'skill://../SKILL.md', 'skill://sample/%2e%2e/secret',
                    'h3c://docs/../../secret', 'skill://missing/SKILL.md'):
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                resources.read(uri)

    def test_skill_directory_and_frontmatter_name_must_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / 'skills' / 'sample'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text('---\nname: other\ndescription: Example\n---\n')
            with mock.patch.object(resources, 'ROOT', root), self.assertRaisesRegex(ValueError, 'name'):
                resources.catalog()

    def test_links_cannot_escape_the_skill_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / 'skills' / 'sample'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text('---\nname: sample\ndescription: Example\n---\n')
            outside = root / 'secret'
            outside.mkdir()
            (outside / 'private').write_text('private')
            linked = skill / 'secret'
            try:
                linked.symlink_to(outside, target_is_directory=True)
            except OSError:
                import _winapi
                _winapi.CreateJunction(str(outside), str(linked))
            try:
                with mock.patch.object(resources, 'ROOT', root), self.assertRaisesRegex(ValueError, 'escape'):
                    resources.catalog()
            finally:
                linked.unlink() if linked.is_symlink() else os.rmdir(linked)

    def test_coverage_classifies_all_nodes_and_skills(self):
        catalog = resources.catalog()
        coverage = catalog['coverage']
        self.assertGreaterEqual(len(coverage['nodes']), 22)
        self.assertEqual(len(coverage['nodes']), len(set(coverage['nodes'])))
        self.assertIn('H3C_ContinuityProtection', coverage['nodes'])
        self.assertIn('H3C_SceneMap', coverage['nodes'])
        self.assertIn('H3C_ChunkMediaSource', coverage['nodes'])
        self.assertIn('H3C_MiniMaxH3ImageStill', coverage['nodes'])
        self.assertIn('H3C_MiniMaxPromptCaption', coverage['nodes'])
        skill_names = {s['frontmatter']['name'] for s in catalog['skills']}
        self.assertEqual(set(coverage['skills']), skill_names)
        self.assertIn('h3-continuity-editing', coverage['skills'])
        self.assertEqual(coverage['features']['replacement_bridges']['exposure'], 'unavailable')
        self.assertEqual(coverage['features']['browser_history']['exposure'], 'browser')
        self.assertTrue(json.dumps(coverage))


class AgentResourceRoutesTest(unittest.IsolatedAsyncioTestCase):
    async def test_resource_route_returns_original_bytes_and_conflict(self):
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer
        from types import SimpleNamespace
        from h3_continuity.agent_api import routes
        app = web.Application()
        instance = SimpleNamespace(routes=web.RouteTableDef())
        routes.register(instance)
        app.add_routes(instance.routes)
        async with TestClient(TestServer(app)) as client:
            catalog = await (await client.get('/h3c/agent/catalog')).json()
            entry = catalog['skills'][0]['resources'][0]
            response = await client.get('/h3c/agent/resource', params={'uri': entry['uri'], 'digest': entry['digest']})
            self.assertEqual(await response.read(), resources.read(entry['uri'])[0])
            response = await client.get('/h3c/agent/resource', params={'uri': entry['uri'], 'digest': 'changed'})
            self.assertEqual(response.status, 409)
            self.assertEqual((await response.json())['error']['code'], 'resource_changed')


if __name__ == '__main__':
    unittest.main()
