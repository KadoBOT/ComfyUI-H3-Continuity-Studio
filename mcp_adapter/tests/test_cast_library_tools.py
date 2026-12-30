"""Unit tests for Workspace Cast Library MCP tools (`CastLibraryTools`)."""

from __future__ import annotations

import json
import unittest

from h3c_mcp.context import Target
from h3c_mcp.tools import StudioTools, get_all_mapped_routes
from h3c_mcp.transport import StudioError


class _FakeClient:
    def __init__(self):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.routes: dict[tuple[str, str], object] = {}

    def on(self, method: str, path: str, response):
        self.routes[(method.upper(), path)] = response

    def json(self, path: str, *, method: str = 'GET', body=None, key=None, timeout=None):
        self.calls.append((method.upper(), path, body))
        key = (method.upper(), path)
        if key not in self.routes:
            raise AssertionError(f'Unexpected request: {method} {path} body={body!r}')
        res = self.routes[key]
        return res(body) if callable(res) else res


class CastLibraryMcpToolsTest(unittest.TestCase):
    def setUp(self):
        self.client = _FakeClient()
        self.tools = StudioTools(self.client, guidance=None)

    def test_routes_are_registered_in_tool_registry(self):
        routes = get_all_mapped_routes()
        self.assertIn('GET /h3c/cast-assets', routes)
        self.assertIn('POST /h3c/cast-assets', routes)
        self.assertIn('PUT /h3c/cast-assets/{id}', routes)
        self.assertIn('DELETE /h3c/cast-assets/{id}', routes)
        self.assertIn('POST /h3c/cast-assets/import', routes)

    def test_list_create_update_and_delete_cast_assets(self):
        self.client.on(
            'GET',
            '/h3c/cast-assets?q=mara&kind=character&tag=lead',
            {'ok': True, 'assets': [{'id': 'cast_1', 'name': 'Mara', 'kind': 'character'}]},
        )
        listed = self.tools.h3_list_cast_assets(q='mara', kind='character', tag='lead')
        self.assertTrue(listed['ok'])
        self.assertEqual(listed['assets'][0]['id'], 'cast_1')

        self.client.on(
            'POST',
            '/h3c/cast-assets',
            {'ok': True, 'asset': {'id': 'cast_1', 'name': 'Mara', 'kind': 'character'}},
        )
        created = self.tools.h3_save_cast_asset(
            name='Mara',
            kind='character',
            description='Detective',
            voice='Low alto',
            tags=['lead'],
        )
        self.assertTrue(created['ok'])
        self.assertEqual(self.client.calls[-1][2]['name'], 'Mara')

        self.client.on(
            'PUT',
            '/h3c/cast-assets/cast_1',
            {'ok': True, 'asset': {'id': 'cast_1', 'name': 'Mara v2', 'kind': 'character'}},
        )
        updated = self.tools.h3_save_cast_asset(asset_id='cast_1', name='Mara v2', tags=['hero'])
        self.assertEqual(updated['asset']['name'], 'Mara v2')

        self.client.on(
            'DELETE',
            '/h3c/cast-assets/cast_1',
            {'ok': True, 'deleted': True, 'id': 'cast_1'},
        )
        deleted = self.tools.h3_delete_cast_asset('cast_1')
        self.assertTrue(deleted['deleted'])

    def test_save_cast_asset_from_native_project_entity(self):
        target = Target(kind='native', project_id='proj_1', timeline_node='2')
        rev = {'project': 3, 'snapshot': 1}
        doc = {
            'title': 'Episode 1',
            'timeline': {
                'bible': {'entities': [{'id': 'e1', 'kind': 'character', 'name': 'Mara', 'pictures': ['image17']}], 'next': 2},
                'pictures': [{'slot': 'image17', 'file': {'filename': 'mara.png', 'subfolder': '', 'type': 'input'}, 'title': 'Mara'}],
                'boxes': [{'id': 'b1', 'prompt': 'Mara enters.'}],
            },
        }
        self.client.on(
            'POST',
            '/h3c/agent/projects/read',
            {'revision': rev, 'document_json': json.dumps(doc)},
        )
        self.client.on(
            'POST',
            '/h3c/cast-assets',
            lambda body: {'ok': True, 'asset': {'id': 'cast_saved', 'name': 'Mara'}, 'echo_entity': body['entity_id']},
        )
        res = self.tools.h3_save_cast_asset(
            target=target,
            expected_revision=rev,
            entity_id='e1',
            tags=['hero'],
        )
        self.assertTrue(res['ok'])
        self.assertEqual(res['echo_entity'], 'e1')
        create_body = self.client.calls[-1][2]
        self.assertEqual(create_body['source_project_id'], 'proj_1')
        self.assertEqual(create_body['tags'], ['hero'])

    def test_import_cast_assets_into_native_project_preserves_prompts(self):
        target = Target(kind='native', project_id='proj_2', timeline_node='1')
        rev = {'project': 5, 'snapshot': 2}
        doc = {
            'title': 'Episode 2',
            'timeline': {
                'bible': {'entities': [], 'next': 1},
                'pictures': [],
                'voice_clips': [],
                'boxes': [{'id': 'b1', 'prompt': 'Original scene prompt must not change.'}],
            },
        }
        self.client.on(
            'POST',
            '/h3c/agent/projects/read',
            {'revision': rev, 'document_json': json.dumps(doc)},
        )
        self.client.on(
            'POST',
            '/h3c/cast-assets/import',
            {
                'ok': True,
                'bible': {
                    'entities': [{'id': 'e1', 'kind': 'character', 'name': 'Mara', 'pictures': ['image17'], 'voice_clip': 'audio4', 'description': 'Detective', 'looks': []}],
                    'next': 2,
                },
                'pictures': [{'slot': 'image17', 'file': {'filename': 'cast_e1_mara.png', 'subfolder': 'h3c_cast_imports', 'type': 'input'}, 'title': 'Mara'}],
                'voice_clips': [{'slot': 'audio4', 'file': {'filename': 'voice_e1_mara.wav', 'subfolder': 'h3c_cast_imports', 'type': 'input'}}],
                'imported': [{'asset_id': 'cast_1', 'entity_id': 'e1', 'name': 'Mara', 'kind': 'character', 'pictures': ['image17'], 'voice_clip': 'audio4'}],
            },
        )
        saved_docs = []

        def _handle_save(body):
            saved_docs.append(body)
            return {'ok': True, 'revision': {'project': 6, 'snapshot': 2}}

        self.client.on('POST', '/h3c/agent/projects/save', _handle_save)

        res = self.tools.h3_import_cast_assets(
            asset_ids=['cast_1'],
            target=target,
            expected_revision=rev,
        )
        self.assertTrue(res['ok'])
        self.assertEqual(res['imported'][0]['pictures'], ['image17'])
        self.assertEqual(res['imported'][0]['voice_clip'], 'audio4')
        self.assertEqual(len(saved_docs), 1)
        saved_tl = saved_docs[0]['document']['timeline']
        # Prompts remain completely untouched
        self.assertEqual(saved_tl['boxes'][0]['prompt'], 'Original scene prompt must not change.')
        self.assertEqual(saved_tl['bible']['entities'][0]['id'], 'e1')

    def test_import_rejects_stale_revision_and_empty_ids(self):
        target = Target(kind='native', project_id='proj_2', timeline_node='1')
        with self.assertRaises(StudioError):
            self.tools.h3_import_cast_assets(asset_ids=[], target=target, expected_revision={'project': 1, 'snapshot': 1})

        self.client.on(
            'POST',
            '/h3c/agent/projects/read',
            {'revision': {'project': 9, 'snapshot': 1}, 'document_json': '{}'},
        )
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_import_cast_assets(asset_ids=['cast_1'], target=target, expected_revision={'project': 1, 'snapshot': 1})
        self.assertEqual(ctx.exception.code, 'revision_conflict')


if __name__ == '__main__':
    unittest.main()
