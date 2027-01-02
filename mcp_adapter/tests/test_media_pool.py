"""Unit tests for Project Media Pool MCP tools."""
import unittest

from h3c_mcp.tools import StudioTools
from h3c_mcp.transport import StudioError


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.long_timeout = 180.0

    def json(self, path, method='GET', body=None, headers=None, key=None, timeout=None):
        self.calls.append((method, path, body))
        return {'ok': True, 'method': method, 'path': path, 'body': body}


class MediaPoolMcpToolsTest(unittest.TestCase):
    def setUp(self):
        self.client = _FakeClient()
        self.tools = StudioTools(self.client, None)

    def test_list_media_pool_encodes_filters(self):
        res = self.tools.h3_media_pool_list(
            project_id='proj 1',
            q='broll',
            kind='video',
            bin_id='bin_1',
            unused_only=True,
            sync=False,
        )
        self.assertTrue(res['ok'])
        method, path, body = self.client.calls[-1]
        self.assertEqual(method, 'GET')
        self.assertTrue(path.startswith('/h3c/projects/proj%201/media-pool?'))
        self.assertIn('q=broll', path)
        self.assertIn('kind=video', path)
        self.assertIn('bin_id=bin_1', path)
        self.assertIn('unused_only=1', path)
        self.assertIn('sync=0', path)
        self.assertIsNone(body)

    def test_bins_crud_and_validation(self):
        self.tools.h3_media_pool_bins(project_id='p1', action='create', name='B-Roll', parent_id='bin_master')
        method, path, body = self.client.calls[-1]
        self.assertEqual(method, 'POST')
        self.assertEqual(path, '/h3c/projects/p1/media-pool/bins')
        self.assertEqual(body, {'action': 'create', 'name': 'B-Roll', 'parent_id': 'bin_master'})

        self.tools.h3_media_pool_bins(project_id='p1', action='rename', bin_id='bin_2', new_name='VO')
        self.assertEqual(self.client.calls[-1][2], {'action': 'rename', 'bin_id': 'bin_2', 'new_name': 'VO'})

        self.tools.h3_media_pool_bins(project_id='p1', action='nest', bin_id='bin_2', parent_id='bin_3')
        self.assertEqual(self.client.calls[-1][2], {'action': 'nest', 'bin_id': 'bin_2', 'parent_id': 'bin_3'})

        self.tools.h3_media_pool_bins(project_id='p1', action='delete', bin_id='bin_2')
        self.assertEqual(self.client.calls[-1][2], {'action': 'delete', 'bin_id': 'bin_2'})

        with self.assertRaises(StudioError):
            self.tools.h3_media_pool_bins(project_id='p1', action='create', name='  ')
        with self.assertRaises(StudioError):
            self.tools.h3_media_pool_bins(project_id='p1', action='rename', bin_id='bin_2', new_name='')

    def test_assets_index_sync_move_remove(self):
        self.tools.h3_media_pool_assets(
            project_id='p1',
            action='index',
            bin_id='bin_2',
            assets=[{'kind': 'video', 'label': 'Shot 1', 'filename': 'shot1.mp4'}],
        )
        self.assertEqual(self.client.calls[-1][0], 'POST')
        self.assertEqual(self.client.calls[-1][1], '/h3c/projects/p1/media-pool/assets')
        self.assertEqual(self.client.calls[-1][2]['bin_id'], 'bin_2')

        self.tools.h3_media_pool_assets(project_id='p1', action='sync')
        self.assertEqual(self.client.calls[-1][2], {'sync': True})

        self.tools.h3_media_pool_assets(project_id='p1', action='move', bin_id='bin_3', asset_ids=['a1', 'a2'])
        self.assertEqual(self.client.calls[-1][1], '/h3c/projects/p1/media-pool/assets/move')
        self.assertEqual(self.client.calls[-1][2], {'asset_ids': ['a1', 'a2'], 'bin_id': 'bin_3'})

        self.tools.h3_media_pool_assets(project_id='p1', action='remove', asset_id='a1')
        self.assertEqual(self.client.calls[-1][0], 'DELETE')
        self.assertEqual(self.client.calls[-1][1], '/h3c/projects/p1/media-pool/assets/a1')

        with self.assertRaises(StudioError):
            self.tools.h3_media_pool_assets(project_id='p1', action='move', bin_id='bin_3', asset_ids=[])
        with self.assertRaises(StudioError):
            self.tools.h3_media_pool_assets(project_id='p1', action='remove', asset_id='')


if __name__ == '__main__':
    unittest.main()
