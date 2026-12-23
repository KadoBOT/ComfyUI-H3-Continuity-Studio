import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import Client
from mcp.client.extension import ClientExtension
from mcp.client.stdio import StdioServerParameters
import mcp_types as types
from pydantic import BaseModel

from tests.support import FixtureStudio
from h3c_mcp.server import create_server
from h3c_mcp.transport import StudioClient


class SkillClient(ClientExtension):
    identifier = 'io.modelcontextprotocol/skills'


class SkillReply(BaseModel):
    skills: list = []
    skill: dict = {}
    resultType: str | None = None
    ttlMs: int | None = None
    cacheScope: str | None = None


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.uri, self.raw = self.host.guidance()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.http = StudioClient(self.host.url, roots=[Path(self.directory.name)])
        self.addCleanup(self.http.close)

    def server(self):
        return create_server(self.http, state_dir=Path(self.directory.name))

    async def test_offline_startup_still_registers_tools_prompts_and_recovers_resources_lazily(self):
        offline_http = StudioClient('http://127.0.0.1:19999', timeout=0.3, roots=[Path(self.directory.name)])
        self.addCleanup(offline_http.close)
        server = create_server(offline_http, state_dir=Path(self.directory.name))
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            self.assertEqual(len(tools), 65)
            prompts = (await client.list_prompts()).prompts
            self.assertEqual({p.name for p in prompts}, {'author_story', 'render_and_review', 'continuity_audit'})
            self.assertEqual((await client.list_resources()).resources, [])
            # Now point client at live fixture host and verify lazy resource sync works without restart.
            offline_http.base_url = self.host.url
            resources = (await client.list_resources()).resources
            self.assertEqual([str(r.uri) for r in resources], [self.uri])

    async def test_mcp_prompts_render_guidance_messages(self):
        async with Client(self.server()) as client:
            prompts = (await client.list_prompts()).prompts
            self.assertEqual(len(prompts), 3)
            got = await client.get_prompt('render_and_review', {'project_id': 'p1', 'timeline_node': '2'})
            self.assertTrue(got.messages)
            self.assertIn('h3_plan_video', got.messages[0].content.text)
            story_prompt = await client.get_prompt('author_story', {'premise': 'Neon chase', 'target_seconds': '45'})
            self.assertTrue(story_prompt.messages)
            story_text = story_prompt.messages[0].content.text
            self.assertIn('action="write"', story_text)
            self.assertIn('action="cast"', story_text)
            self.assertIn('upsert_cast_entity', story_text)

    async def test_tool_annotations_distinguish_read_only_write_and_destructive(self):
        async with Client(self.server()) as client:
            by_name = {t.name: t for t in (await client.list_tools()).tools}
            self.assertTrue(by_name['h3_job_status'].annotations.read_only_hint)
            self.assertFalse(by_name['h3_job_status'].annotations.destructive_hint)
            self.assertTrue(by_name['h3_library_search'].annotations.read_only_hint)
            self.assertFalse(by_name['h3_library_search'].annotations.destructive_hint)
            self.assertFalse(by_name['h3_takes_delete'].annotations.read_only_hint)
            self.assertTrue(by_name['h3_takes_delete'].annotations.destructive_hint)

    async def test_view_image_returns_mcp_image_content_and_metadata(self):
        png = b'\x89PNG\r\n\x1a\n' + b'\x00' * 12
        self.host.routes[('GET', '/view?filename=shot.png&subfolder=h3_sequences%2Fseq1&type=output')] = (
            200, png, {'Content-Type': 'image/png'},
        )
        async with Client(self.server()) as client:
            res = await client.call_tool('h3_view_image', {'filename': 'shot.png', 'subfolder': 'h3_sequences/seq1'})
            self.assertFalse(res.is_error)
            self.assertEqual(len(res.content), 2)
            self.assertEqual(res.content[1].type, 'image')
            self.assertEqual(res.content[1].mime_type, 'image/png')
            self.assertEqual(base64.b64decode(res.content[1].data), png)
            self.assertEqual(res.structured_content['size'], len(png))

    async def test_job_status_wait_seconds_polls_until_terminal(self):
        calls = {'n': 0}

        def job_handler(request):
            calls['n'] += 1
            state = 'running' if calls['n'] < 2 else 'succeeded'
            return 200, {'id': 'j1', 'state': state, 'artifacts': []}

        self.host.routes[('GET', '/h3c/api/v1/jobs/j1')] = job_handler
        async with Client(self.server()) as client:
            res = await client.call_tool('h3_job_status', {'job': {'kind': 'managed', 'id': 'j1'}, 'wait_seconds': 3})
            self.assertFalse(res.is_error)
            self.assertEqual(res.structured_content['state'], 'succeeded')
            self.assertGreaterEqual(calls['n'], 2)

    async def test_real_sdk_skills_and_resource_bytes(self):
        from h3c_mcp.skills import GetSkillParams
        async with Client(self.server(), extensions=[SkillClient()]) as client:
            self.assertEqual(client.server_capabilities.extensions['io.modelcontextprotocol/skills'], {})
            reply = await client.session.send_request(types.Request(method='skills/list', params=types.PaginatedRequestParams()), SkillReply)
            self.assertEqual(reply.skills[0]['uri'], self.uri)
            self.assertEqual(reply.resultType, 'complete')
            self.assertEqual(reply.cacheScope, 'private')
            one = await client.session.send_request(types.Request(method='skills/get', params=GetSkillParams(uri=self.uri)), SkillReply)
            self.assertEqual(one.skill['frontmatter']['name'], 'h3-continuity-video')
            content = (await client.read_resource(self.uri)).contents[0]
            self.assertEqual(content.text.encode(), self.raw)

    async def test_unknown_skill_and_unadvertised_directory_are_rejected(self):
        from h3c_mcp.skills import GetSkillParams
        from mcp.shared.exceptions import MCPError
        async with Client(self.server(), extensions=[SkillClient()]) as client:
            with self.assertRaises(MCPError) as raised:
                await client.session.send_request(types.Request(method='skills/get', params=GetSkillParams(uri='skill://missing/SKILL.md')), SkillReply)
            self.assertEqual(raised.exception.code, -32602)
            with self.assertRaises(MCPError) as res_err:
                await client.read_resource('skill://missing/SKILL.md')
            self.assertEqual(res_err.exception.code, -32602)
            with self.assertRaises(MCPError):
                await client.session.send_request(types.Request(method='resources/directory/read', params=GetSkillParams(uri='skill://h3-continuity-video')), SkillReply)

    async def test_tools_work_without_client_skill_extension(self):
        async with Client(self.server()) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            self.assertIn('h3_save_project', names)
            self.assertIn('h3_timeline_edit', names)
            self.assertNotIn('http_request', names)
            result = await client.call_tool('h3_capabilities', {})
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content['agent_api_version'], 1)

    async def test_managed_document_string_preserves_seed_and_conflict(self):
        project = dict(id='p1', revision=1, profile='fixed', profile_sha256='a' * 64,
                       timeline=dict(boxes=[dict(id='a', seed=18446744073709551615)]), consumer={'opaque': 'keep'})
        self.host.routes[('GET', '/h3c/api/v1/projects/p1')] = (200, project)
        self.host.routes[('PUT', '/h3c/api/v1/projects/p1')] = (409, {'error': {'code': 'revision_conflict', 'message': 'Changed', 'details': {'current_revision': 2}}})
        async with Client(self.server()) as client:
            result = await client.call_tool('h3_get_project', {'target': {'kind': 'managed', 'id': 'p1'}})
            self.assertFalse(result.is_error)
            view = result.structured_content
            self.assertEqual(json.loads(view['document_json'])['timeline']['boxes'][0]['seed'], 18446744073709551615)
            result = await client.call_tool('h3_save_project', {'target': {'kind': 'managed', 'id': 'p1'}, 'expected_revision': {'project': 1}, 'document_json': view['document_json']})
            self.assertTrue(result.is_error)
            self.assertEqual(result.structured_content['error']['code'], 'revision_conflict')
            self.assertFalse(any('/h3c/agent/projects/' in request['path'] for request in self.host.requests))

    async def test_real_stdio_launcher_can_discover_tools(self):
        parameters = StdioServerParameters(command=sys.executable, args=['-m', 'h3c_mcp', '--studio-url', self.host.url,
            '--workspace-root', self.directory.name, '--state-dir', self.directory.name])
        async with Client(parameters) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            self.assertIn('h3_read_guidance', names)
            self.assertIn('h3_library_search', names)
            content = (await client.read_resource(self.uri)).contents[0]
            self.assertEqual(content.text.encode(), self.raw)

    async def test_legacy_client_can_read_guidance(self):
        async with Client(self.server(), mode='legacy') as client:
            self.assertNotEqual(client.protocol_version, '2026-07-28')
            result = await client.call_tool('h3_read_guidance', {'uri': self.uri})
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content['text'].encode(), self.raw)

    async def test_catalog_rejects_a_skill_file_missing_from_resource_inventory(self):
        from h3c_mcp.guidance import Guidance
        from h3c_mcp.transport import StudioError
        self.host.catalog['resources'] = []
        with self.assertRaisesRegex(StudioError, 'catalog'):
            Guidance(self.http).catalog()

    async def test_changed_resource_is_not_returned_under_its_old_manifest(self):
        from h3c_mcp.guidance import Guidance
        from h3c_mcp.transport import StudioError
        guidance = Guidance(self.http)
        guidance.catalog()
        resource_path = next(path for (method, path) in self.host.routes if path.startswith('/h3c/agent/resource?'))
        self.host.routes[('GET', resource_path)] = (200, b'new bytes')
        with self.assertRaisesRegex(StudioError, 'hash changed'):
            guidance.read(self.uri)
        self.assertIsNone(guidance.current)
