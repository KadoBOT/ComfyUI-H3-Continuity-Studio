"""Unit tests for MCP delivery, audio stem, and NLE interchange export tools."""

import json
from pathlib import Path
import tempfile
import unittest

from h3c_mcp.tools import StudioTools, Target
from h3c_mcp.transport import StudioClient
from tests.support import FixtureStudio


class DeliveryToolsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.client = StudioClient(self.host.url, timeout=5.0, roots=[Path(self.directory.name)])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, Path(self.directory.name))
        self.native_target = Target(kind='native', project_id='p1', timeline_node='2')
        self.managed_target = Target(kind='managed', id='proj-123')
        self.native_rev = {'project': 1, 'snapshot': 1}
        self.managed_rev = {'revision': 1}

        context_resp = {
            'ok': True,
            'name': 'demo_seq',
            'project_id': 'p1',
            'timeline': {'version': 1, 'boxes': [{'id': 'b1', 'frames': 24, 'seed': 1, 'prompt': 'A'}]},
            'settings': {'width': 1280, 'height': 720},
            'story_settings': {},
            'workflow': {'ui': {'nodes': []}, 'api': {}},
            'prompt': {},
            'outputs': [],
            'fields': {},
            'timeline_node': '2',
        }
        self.host.routes[('POST', '/h3c/agent/projects/context')] = (200, context_resp)
        self.host.routes[('POST', '/h3c/timeline/video/build')] = lambda req: (200, {'ok': True, 'echo': json.loads(req['body'])})
        self.host.routes[('POST', '/h3c/timeline/export/stems')] = lambda req: (200, {'ok': True, 'echo': json.loads(req['body'])})
        self.host.routes[('POST', '/h3c/timeline/export/interchange')] = lambda req: (200, {'ok': True, 'echo': json.loads(req['body'])})
        self.host.routes[('POST', '/h3c/api/v1/projects/proj-123/export')] = lambda req: (200, {'api_version': 1, 'echo': json.loads(req['body'])})

    def test_build_video_native_default_and_mezzanine_options(self):
        res_default = self.tools.h3_timeline_build_video(self.native_target, self.native_rev, quality='master')
        self.assertTrue(res_default['ok'])
        self.assertEqual(res_default['echo']['quality'], 'master')
        self.assertNotIn('profile', res_default['echo'])

        res_prores = self.tools.h3_timeline_build_video(
            self.native_target,
            self.native_rev,
            quality='master',
            profile='prores_422_hq_mov',
            audio_routing='mix',
            generated_gain_db=-2.0,
            soundtrack_gain_db=-4.0,
            export_stems=True,
            stem_format='flac',
        )
        self.assertEqual(res_prores['echo']['profile'], 'prores_422_hq_mov')
        self.assertEqual(res_prores['echo']['audio_routing'], 'mix')
        self.assertEqual(res_prores['echo']['generated_gain_db'], -2.0)
        self.assertEqual(res_prores['echo']['soundtrack_gain_db'], -4.0)
        self.assertTrue(res_prores['echo']['export_stems'])
        self.assertEqual(res_prores['echo']['stem_format'], 'flac')

    def test_build_video_managed_routes_to_project_export(self):
        res = self.tools.h3_timeline_build_video(
            self.managed_target,
            self.managed_rev,
            quality='master',
            profile='ffv1_mkv',
        )
        self.assertEqual(res['echo']['kind'], 'video')
        self.assertEqual(res['echo']['profile'], 'ffv1_mkv')

    def test_export_stems_native_and_managed(self):
        native_res = self.tools.h3_export_stems(
            self.native_target, self.native_rev, stem_format='wav', audio_routing='mix', generated_gain_db=-1.5
        )
        self.assertEqual(native_res['echo']['stem_format'], 'wav')
        self.assertEqual(native_res['echo']['audio_routing'], 'mix')
        self.assertEqual(native_res['echo']['generated_gain_db'], -1.5)

        managed_res = self.tools.h3_export_stems(
            self.managed_target, self.managed_rev, stem_format='flac', audio_routing='generated_only'
        )
        self.assertEqual(managed_res['echo']['kind'], 'stems')
        self.assertEqual(managed_res['echo']['stem_format'], 'flac')
        self.assertEqual(managed_res['echo']['audio_routing'], 'generated_only')

    def test_export_interchange_native_and_managed(self):
        native_res = self.tools.h3_export_interchange(self.native_target, self.native_rev, format='otio', fps=24.0)
        self.assertEqual(native_res['echo']['format'], 'otio')
        self.assertEqual(native_res['echo']['fps'], 24.0)

        managed_res = self.tools.h3_export_interchange(self.managed_target, self.managed_rev, format='fcpxml')
        self.assertEqual(managed_res['echo']['kind'], 'interchange')
        self.assertEqual(managed_res['echo']['format'], 'fcpxml')


if __name__ == '__main__':
    unittest.main()
