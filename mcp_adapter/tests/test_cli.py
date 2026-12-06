import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import FixtureStudio


class CLITest(unittest.TestCase):
    def test_diagnostic_launcher_works_outside_the_checkout(self):
        host = FixtureStudio()
        self.addCleanup(host.close)
        host.routes[('GET', '/h3c/agent/catalog')] = (200, {'agent_api_version': 1, 'skills': [{}]})
        host.routes[('GET', '/h3c/api/v1/capabilities')] = (200, {'profiles': [], 'readiness': {'render': False}})
        with tempfile.TemporaryDirectory(prefix='h3c path with spaces ') as directory:
            result = subprocess.run([sys.executable, '-m', 'h3c_mcp', '--studio-url', host.url, '--timeout', '15', '--check'],
                                    cwd=directory, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['skills'], 1)
        self.assertEqual(result.stderr, '')

    def test_timeout_env_var_is_validated(self):
        env = {**os.environ, 'H3C_STUDIO_TIMEOUT': 'not-a-number'}
        result = subprocess.run([sys.executable, '-m', 'h3c_mcp', '--studio-url', 'http://127.0.0.1:8188', '--check'],
                                capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'invalid_arguments')

    def test_one_tool_call_runs_without_an_mcp_client(self):
        host = FixtureStudio()
        self.addCleanup(host.close)
        host.routes[('POST', '/h3c/agent/projects/read')] = (200, {
            'revision': {'project': 1, 'snapshot': 0},
            'unsupported_features': ['scène-map-1 😀'],
            'checkpoints': [],
        })
        target = {'kind': 'native', 'project_id': 'p1', 'timeline_node': '2'}
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'arguments.json')
            with open(path, 'w', encoding='utf-8') as stream:
                json.dump({'target': target}, stream)
            for source, stdin in ((json.dumps({'target': target}), None), ('@' + path, None), ('-', json.dumps({'target': target}))):
                with self.subTest(source=source[:1]):
                    result = subprocess.run([sys.executable, '-m', 'h3c_mcp', '--studio-url', host.url, '--state-dir', directory,
                                             '--call', 'h3_get_project', '--arguments', source], input=stdin, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)['unsupported_features'], ['scène-map-1 😀'])
        self.assertEqual(json.loads(host.requests[-1]['body']), {'target': target})

    def test_async_and_image_tools_work_via_cli_call(self):
        host = FixtureStudio()
        self.addCleanup(host.close)
        host.routes[('GET', '/h3c/api/v1/jobs/j1')] = (200, {'id': 'j1', 'state': 'succeeded', 'artifacts': []})
        png = b'\x89PNG\r\n\x1a\n' + b'\x00' * 16
        host.routes[('GET', '/view?filename=frame.png&subfolder=&type=output')] = (200, png, {'Content-Type': 'image/png'})
        with tempfile.TemporaryDirectory() as directory:
            job_res = subprocess.run(
                [sys.executable, '-m', 'h3c_mcp', '--studio-url', host.url, '--state-dir', directory,
                 '--call', 'h3_job_status', '--arguments', json.dumps({'job': {'kind': 'managed', 'id': 'j1'}})],
                capture_output=True, text=True,
            )
            self.assertEqual(job_res.returncode, 0, job_res.stderr)
            self.assertEqual(json.loads(job_res.stdout)['state'], 'succeeded')

            img_res = subprocess.run(
                [sys.executable, '-m', 'h3c_mcp', '--studio-url', host.url, '--state-dir', directory,
                 '--call', 'h3_view_image', '--arguments', json.dumps({'filename': 'frame.png'})],
                capture_output=True, text=True,
            )
            self.assertEqual(img_res.returncode, 0, img_res.stderr)
            parsed = json.loads(img_res.stdout)
            self.assertEqual(parsed['mime_type'], 'image/png')
            self.assertEqual(parsed['size'], len(png))

    def test_one_tool_call_reports_errors_as_json(self):
        host = FixtureStudio()
        self.addCleanup(host.close)
        for arguments in (['--call', 'h3_missing'], ['--call', 'h3_get_project', '--arguments', '{"target":{"kind":"native"}}'],
                          ['--call', 'h3_get_project', '--arguments', '[1]'], ['--arguments', '{}']):
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, '-m', 'h3c_mcp', '--studio-url', host.url, *arguments], capture_output=True, text=True)
                self.assertEqual(result.returncode, 1 if '--call' in arguments else 2, result.stderr)
                if '--call' in arguments:
                    self.assertFalse(json.loads(result.stderr)['ok'])
        self.assertEqual(host.requests, [])

    def test_import_and_help_require_no_host_dependencies(self):
        result = subprocess.run([sys.executable, '-c', "import sys,h3c_mcp; assert 'torch' not in sys.modules; assert 'folder_paths' not in sys.modules"], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run([sys.executable, '-m', 'h3c_mcp', '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--studio-url', result.stdout)
        self.assertIn('--timeout', result.stdout)
