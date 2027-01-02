import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import StudioTools
from h3c_mcp.transport import StudioClient
from tests.support import FixtureStudio


class BackupSettingsToolsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = FixtureStudio()
        self.addCleanup(self.fixture.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = StudioClient(self.fixture.url, roots=[self.root])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, self.root)

    def test_backup_settings_get_and_update(self):
        stored = {
            'enabled': True,
            'interval_minutes': 5,
            'max_auto_backups': 10,
            'pre_destructive_enabled': True,
        }

        def _get(_req):
            return 200, {'ok': True, 'settings': dict(stored)}

        def _post(req):
            body = json.loads(req['body'].decode())
            stored.update(body)
            return 200, {'ok': True, 'settings': dict(stored)}

        self.fixture.routes[('GET', '/h3c/projects/backup-settings')] = _get
        self.fixture.routes[('POST', '/h3c/projects/backup-settings')] = _post

        res_get = self.tools.h3_backup_settings(action='get')
        self.assertEqual(res_get['settings']['interval_minutes'], 5)

        res_upd = self.tools.h3_backup_settings(
            action='update',
            enabled=True,
            interval_minutes=2,
            max_auto_backups=20,
            pre_destructive_enabled=False,
        )
        self.assertEqual(res_upd['settings']['interval_minutes'], 2)
        self.assertEqual(res_upd['settings']['max_auto_backups'], 20)
        self.assertEqual(res_upd['settings']['pre_destructive_enabled'], False)

    def test_checkpoints_save_forwards_kind(self):
        seen_bodies = []
        self.fixture.routes[('GET', '/h3c/projects/proj_1')] = (
            200,
            {'project': {'id': 'proj_1', 'sequence': 'seq_1', 'timeline': {'boxes': []}}},
        )

        def _save_cp(req):
            body = json.loads(req['body'].decode())
            seen_bodies.append(body)
            return 200, {
                'checkpoint': {
                    'id': 'cp_1',
                    'project_id': 'proj_1',
                    'name': body['name'],
                    'kind': body['kind'],
                },
                'skipped': False,
            }

        self.fixture.routes[('POST', '/h3c/projects/proj_1/checkpoints')] = _save_cp

        res = self.tools.h3_checkpoints(
            action='save',
            project_id='proj_1',
            name='Before bulk edit',
            kind='pre_destructive',
        )
        self.assertEqual(res['checkpoint']['kind'], 'pre_destructive')
        self.assertEqual(seen_bodies[-1]['kind'], 'pre_destructive')


if __name__ == '__main__':
    unittest.main()
