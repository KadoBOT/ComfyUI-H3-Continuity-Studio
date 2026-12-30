import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import FixtureStudio
from h3c_mcp import transport


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = transport.StudioClient(self.host.url + '/comfy', token='secret-token', timeout=20, roots=[self.root])
        self.addCleanup(self.client.close)

    def test_timeout_tiers_are_computed(self):
        self.assertEqual(self.client.timeout, 20.0)
        self.assertEqual(self.client.long_timeout, 180.0)
        slow = transport.StudioClient(self.host.url, timeout=60, roots=[self.root])
        self.addCleanup(slow.close)
        self.assertEqual(slow.long_timeout, 240.0)

    def test_still_import_preserves_original_filename_and_extension(self):
        path = self.root / 'hero_frame.webp'
        path.write_bytes(b'original-image')
        self.host.routes[('POST', '/comfy/h3c/stills/import')] = (200, {'ok': True, 'file': {'filename': 'stored.webp'}})
        result = self.client.import_still(str(path))
        self.assertTrue(result['ok'])
        body = self.host.requests[-1]['body']
        self.assertIn(b'name="image"; filename="hero_frame.webp"', body)
        self.assertIn(b'original-image', body)

    def test_upload_comfy_image_and_import_video_multipart(self):
        img = self.root / 'ref.jpg'
        img.write_bytes(b'\xff\xd8\xffraw-jpg')
        self.host.routes[('POST', '/comfy/upload/image')] = (200, {'name': 'ref.jpg', 'subfolder': 'refs', 'type': 'input'})
        up = self.client.upload_comfy_image(str(img), subfolder='refs', overwrite=True)
        self.assertEqual(up['name'], 'ref.jpg')
        self.assertIn(b'filename="ref.jpg"', self.host.requests[-1]['body'])
        self.assertIn(b'name="subfolder"', self.host.requests[-1]['body'])

        vid = self.root / 'clip.mp4'
        vid.write_bytes(b'mp4-bytes')
        self.host.routes[('POST', '/comfy/h3c/timeline/import-video')] = (200, {'ok': True, 'entry': {'stem': 's1', 'played_frames': 48}})
        imp = self.client.import_video(str(vid), sequence='seq1', box_id='b1', seed=7)
        self.assertTrue(imp['ok'])
        vbody = self.host.requests[-1]['body']
        self.assertIn(b'name="sequence"', vbody)
        self.assertIn(b'seq1', vbody)
        self.assertIn(b'name="video"; filename="clip.mp4"', vbody)
        self.assertIn(b'mp4-bytes', vbody)

    def test_download_raw_and_fetch_bytes(self):
        payload = b'\x89PNG\r\n\x1a\n1234'
        self.host.routes[('GET', '/comfy/view?filename=a.png')] = (200, payload, {'Content-Type': 'image/png; charset=binary'})
        raw, mime = self.client.fetch_bytes('/view?filename=a.png')
        self.assertEqual(raw, payload)
        self.assertEqual(mime, 'image/png')

        dest = self.root / 'sub' / 'a.png'
        saved = self.client.download_raw('/view?filename=a.png', dest)
        self.assertEqual(dest.read_bytes(), payload)
        self.assertEqual(saved['sha256'], hashlib.sha256(payload).hexdigest())
        self.assertEqual(saved['size'], len(payload))
        self.assertEqual(saved['content_type'], 'image/png')

    def test_proxy_prefix_auth_and_idempotency(self):
        self.host.routes[('POST', '/comfy/create')] = (200, {'ok': True})
        self.client.json('/create', method='POST', body={'seed': 18446744073709551615}, key='saved-key')
        request = self.host.requests[-1]
        self.assertEqual(request['headers']['Authorization'], 'Bearer secret-token')
        self.assertEqual(request['headers']['Idempotency-Key'], 'saved-key')
        self.assertEqual(json.loads(request['body'])['seed'], 18446744073709551615)

    def test_errors_preserve_code_and_redact_credentials(self):
        self.host.routes[('GET', '/comfy/error')] = (409, {'error': {'code': 'revision_conflict', 'message': 'secret-token rejected', 'details': {'token': 'secret-token'}}})
        with self.assertRaises(transport.StudioError) as raised:
            self.client.json('/error')
        self.assertEqual(raised.exception.code, 'revision_conflict')
        self.assertNotIn('secret-token', str(raised.exception))
        self.assertNotIn('secret-token', repr(raised.exception.details))

    def test_storage_error_code_is_preserved_when_detail_code_is_absent(self):
        self.host.routes[('POST', '/comfy/h3c/agent/projects/save')] = (
            503,
            {
                'ok': False,
                'error': 'Studio storage is temporarily busy. Please try again in a moment.',
                'error_code': 'storage_busy',
                'retryable': True,
            },
            {'Retry-After': '1'},
        )
        with self.assertRaises(transport.StudioError) as raised:
            self.client.json('/h3c/agent/projects/save', method='POST', body={})
        self.assertEqual(raised.exception.code, 'storage_busy')
        self.assertEqual(raised.exception.status, 503)
        self.assertTrue(raised.exception.details.get('retryable'))
        self.assertIn('temporarily busy', str(raised.exception))

        # Nested detail.code still takes precedence over top-level error_code
        self.host.routes[('POST', '/comfy/h3c/agent/projects/save')] = (
            409,
            {
                'ok': False,
                'error': {'code': 'revision_conflict', 'message': 'Stale revision'},
                'error_code': 'storage_error',
            },
        )
        with self.assertRaises(transport.StudioError) as raised:
            self.client.json('/h3c/agent/projects/save', method='POST', body={})
        self.assertEqual(raised.exception.code, 'revision_conflict')

    def test_preparation_errors_keep_paths_messages_and_top_level_details(self):
        errors = [dict(path='timeline.timed_text.audio_sha256', message='secret-token source mismatch')]
        self.host.routes[('POST', '/comfy/prepare')] = (400, dict(ok=False, errors=errors))
        with self.assertRaises(transport.StudioError) as raised:
            self.client.json('/prepare', method='POST', body={})
        self.assertEqual(raised.exception.path, errors[0]['path'])
        self.assertIn('source mismatch', str(raised.exception))
        self.assertEqual(raised.exception.details['errors'][0]['message'], '[redacted] source mismatch')
        self.assertNotIn('secret-token', str(raised.exception))
        self.assertNotIn('secret-token', repr(raised.exception.details))
        self.host.routes[('POST', '/comfy/prepare')] = (409, dict(error='Wiring changed', code='workflow_wiring_conflict', library_revision=4))
        with self.assertRaises(transport.StudioError) as raised:
            self.client.json('/prepare', method='POST', body={})
        self.assertEqual(raised.exception.code, 'workflow_wiring_conflict')
        self.assertEqual(raised.exception.details['library_revision'], 4)

    def test_native_http_200_failure_is_an_error(self):
        self.host.routes[('GET', '/comfy/native')] = (200, {'ok': False, 'error': 'no snapshot'})
        with self.assertRaisesRegex(transport.StudioError, 'no snapshot'):
            self.client.json('/native')

    def test_failed_job_status_keeps_its_recovery_evidence(self):
        job = {'state': 'failed', 'id': 'job1', 'error': {'code': 'execution_failed', 'message': 'inspect attempt'}, 'attempts': ['evidence']}
        self.host.routes[('GET', '/comfy/job')] = (200, job)
        self.assertEqual(self.client.json('/job'), job)

    def test_redirect_is_not_followed(self):
        other = FixtureStudio()
        self.addCleanup(other.close)
        self.host.routes[('GET', '/comfy/redirect')] = (302, {}, {'Location': other.url + '/stolen'})
        with self.assertRaises(transport.StudioError):
            self.client.json('/redirect')
        self.assertEqual(other.requests, [])

    def test_unsafe_origins_and_paths_are_rejected(self):
        for url in ('file:///tmp', 'https://user:pass@example.com', self.host.url + '/?secret=1'):
            with self.subTest(url=url), self.assertRaises(transport.StudioError):
                transport.StudioClient(url)
        for path in ('https://example.com/data', '//example.com', '/../private', '/%2e%2e/private', '/a\\b', '/ok#fragment'):
            with self.subTest(path=path), self.assertRaises(transport.StudioError):
                self.client.json(path)

    def test_bad_json_and_response_limits(self):
        for content in (b'{"n": NaN}', b'[]', b'not json'):
            self.host.routes[('GET', '/comfy/bad')] = (200, content)
            with self.assertRaises(transport.StudioError):
                self.client.json('/bad')
        self.host.routes[('GET', '/comfy/big')] = (200, b'x' * 64)
        with mock.patch.object(transport, 'MAX_JSON', 32), self.assertRaises(transport.StudioError):
            self.client.json('/big')

    def test_failed_download_preserves_destination(self):
        output = self.root / 'film.mp4'
        output.write_bytes(b'previous-output')
        self.host.routes[('GET', '/comfy/artifact')] = (200, b'changed')
        descriptor = dict(download_url='/artifact', size=7, sha256=hashlib.sha256(b'correct').hexdigest())
        with self.assertRaises(transport.StudioError):
            self.client.download(descriptor, output)
        self.assertEqual(output.read_bytes(), b'previous-output')
        descriptor['sha256'] = hashlib.sha256(b'changed').hexdigest()
        self.client.download(descriptor, output)
        self.assertEqual(output.read_bytes(), b'changed')

    def test_download_error_body_is_bounded(self):
        self.host.routes[('GET', '/comfy/artifact')] = (500, b'x' * 64)
        descriptor = dict(download_url='/artifact', size=1, sha256='a' * 64)
        with mock.patch.object(transport, 'MAX_JSON', 32), self.assertRaises(transport.StudioError) as error:
            self.client.download(descriptor, self.root / 'output')
        self.assertEqual(error.exception.code, 'response_too_large')

    def test_local_files_stay_inside_roots(self):
        with self.assertRaises(transport.StudioError):
            self.client.download({}, self.root.parent / 'outside.mp4')

    def test_upload_sends_original_bytes_not_adapter_path(self):
        source = self.root / 'private-name.wav'
        source.write_bytes(b'original-media')
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        self.host.routes[('POST', '/comfy/h3c/api/v1/assets')] = (201, {'sha256': digest, 'id': 'asset'})
        self.assertEqual(self.client.upload(source, 'audio')['id'], 'asset')
        body = self.host.requests[-1]['body']
        self.assertIn(b'original-media', body)
        self.assertNotIn(str(source).encode(), body)

    def test_import_project_archive_rejects_missing_or_directory_path(self):
        with self.assertRaises(transport.StudioError) as missing_err:
            self.client.import_project_archive(self.root / 'does_not_exist.h3c-archive.zip')
        self.assertEqual(missing_err.exception.code, 'invalid_arguments')

        subdir = self.root / 'a_directory'
        subdir.mkdir()
        with self.assertRaises(transport.StudioError) as dir_err:
            self.client.import_project_archive(subdir)
        self.assertEqual(dir_err.exception.code, 'invalid_arguments')


if __name__ == '__main__':
    unittest.main()
