"""Unit tests for MCP delivery and audio stem export tools."""

import json
from pathlib import Path
import tempfile
import unittest

from h3c_mcp.tools import StudioTools, Target
from h3c_mcp.transport import StudioClient, StudioError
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
        self.managed_rev = {'project': 3}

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
        self.host.routes[('POST', '/h3c/timeline/export/subtitles')] = lambda req: (200, {'ok': True, 'echo': json.loads(req['body'])})
        self.host.routes[('POST', '/h3c/timeline/import/subtitles')] = lambda req: (200, {'ok': True, 'echo': json.loads(req['body'])})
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
        self.assertEqual(res['echo']['expected_revision'], 3)

        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_timeline_build_video(self.managed_target, {'revision': 3}, quality='master')
        self.assertEqual(ctx.exception.code, 'revision_conflict')

    def test_build_video_forwards_in_out_range_native_and_managed(self):
        native_res = self.tools.h3_timeline_build_video(
            self.native_target,
            self.native_rev,
            quality='master',
            in_frame=12,
            out_frame=60,
        )
        self.assertEqual(native_res['echo']['in_frame'], 12)
        self.assertEqual(native_res['echo']['out_frame'], 60)

        managed_res = self.tools.h3_timeline_build_video(
            self.managed_target,
            self.managed_rev,
            quality='master',
            profile='prores_422_mov',
            in_frame=24,
            out_frame=72,
        )
        self.assertEqual(managed_res['echo']['kind'], 'video')
        self.assertEqual(managed_res['echo']['in_frame'], 24)
        self.assertEqual(managed_res['echo']['out_frame'], 72)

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
        self.assertEqual(managed_res['echo']['expected_revision'], 3)
        self.assertEqual(managed_res['echo']['stem_format'], 'flac')
        self.assertEqual(managed_res['echo']['audio_routing'], 'generated_only')

        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_export_stems(self.managed_target, {'revision': 3}, stem_format='wav')
        self.assertEqual(ctx.exception.code, 'revision_conflict')

        # Verify managed_project_path URL-quotes project IDs with slashes/special characters
        quoted_target = Target(kind='managed', id='proj/with space')
        self.host.routes[('POST', '/h3c/api/v1/projects/proj%2Fwith%20space/export')] = lambda req: (
            200,
            {'api_version': 1, 'echo': json.loads(req['body'])},
        )
        quoted_res = self.tools.h3_export_stems(quoted_target, self.managed_rev, stem_format='wav')
        self.assertEqual(quoted_res['echo']['expected_revision'], 3)

    def test_export_interchange_native_and_managed(self):
        native_res = self.tools.h3_export_interchange(
            self.native_target, self.native_rev, format='fcpxml', output_fps=24.0, media_path_mode='relative'
        )
        self.assertEqual(native_res['echo']['format'], 'fcpxml')
        self.assertEqual(native_res['echo']['output_fps'], 24.0)
        self.assertEqual(native_res['echo']['media_path_mode'], 'relative')

        managed_res = self.tools.h3_export_interchange(
            self.managed_target, self.managed_rev, format='edl', start_tc_frames=86400
        )
        self.assertEqual(managed_res['echo']['kind'], 'interchange')
        self.assertEqual(managed_res['echo']['expected_revision'], 3)
        self.assertEqual(managed_res['echo']['format'], 'edl')
        self.assertEqual(managed_res['echo']['start_tc_frames'], 86400)

    def test_build_video_and_export_stems_forward_loudness_options(self):
        native_video = self.tools.h3_timeline_build_video(
            self.native_target,
            self.native_rev,
            quality='master',
            loudness_preset='streaming_14',
        )
        self.assertEqual(native_video['echo']['loudness_preset'], 'streaming_14')
        self.assertNotIn('loudness_target_lufs', native_video['echo'])

        managed_video = self.tools.h3_timeline_build_video(
            self.managed_target,
            self.managed_rev,
            quality='master',
            loudness_preset='broadcast_24',
            loudness_target_lufs=-23.0,
        )
        self.assertEqual(managed_video['echo']['kind'], 'video')
        self.assertEqual(managed_video['echo']['loudness_preset'], 'broadcast_24')
        self.assertEqual(managed_video['echo']['loudness_target_lufs'], -23.0)

        native_stems = self.tools.h3_export_stems(
            self.native_target,
            self.native_rev,
            stem_format='flac',
            loudness_preset='podcast_16',
        )
        self.assertEqual(native_stems['echo']['loudness_preset'], 'podcast_16')

        managed_stems = self.tools.h3_export_stems(
            self.managed_target,
            self.managed_rev,
            stem_format='wav',
            loudness_target_lufs=-18.0,
        )
        self.assertEqual(managed_stems['echo']['kind'], 'stems')
        self.assertEqual(managed_stems['echo']['loudness_target_lufs'], -18.0)

    def test_export_subtitles_and_video_burn_in_native_and_managed(self):
        native_sub = self.tools.h3_export_subtitles(
            self.native_target,
            self.native_rev,
            format='vtt',
            source='dialogue',
            include_speakers=True,
            in_frame=24,
            out_frame=96,
        )
        self.assertEqual(native_sub['echo']['format'], 'vtt')
        self.assertEqual(native_sub['echo']['source'], 'dialogue')
        self.assertTrue(native_sub['echo']['include_speakers'])
        self.assertEqual(native_sub['echo']['in_frame'], 24)
        self.assertEqual(native_sub['echo']['out_frame'], 96)

        managed_sub = self.tools.h3_export_subtitles(
            self.managed_target,
            self.managed_rev,
            format='srt',
            source='timed_text',
        )
        self.assertEqual(managed_sub['echo']['kind'], 'subtitles')
        self.assertEqual(managed_sub['echo']['expected_revision'], 3)
        self.assertEqual(managed_sub['echo']['format'], 'srt')
        self.assertEqual(managed_sub['echo']['source'], 'timed_text')

        native_vid = self.tools.h3_timeline_build_video(
            self.native_target,
            self.native_rev,
            quality='master',
            export_subtitles=True,
            subtitle_format='both',
            subtitle_source='both',
            subtitle_include_speakers=True,
            burn_in_captions=True,
        )
        self.assertTrue(native_vid['echo']['export_subtitles'])
        self.assertEqual(native_vid['echo']['subtitle_format'], 'both')
        self.assertEqual(native_vid['echo']['subtitle_source'], 'both')
        self.assertTrue(native_vid['echo']['subtitle_include_speakers'])
        self.assertTrue(native_vid['echo']['burn_in_captions'])

        managed_vid = self.tools.h3_timeline_build_video(
            self.managed_target,
            self.managed_rev,
            quality='master',
            burn_in_captions=True,
            subtitle_source='dialogue',
        )
        self.assertEqual(managed_vid['echo']['kind'], 'video')
        self.assertTrue(managed_vid['echo']['burn_in_captions'])
        self.assertEqual(managed_vid['echo']['subtitle_source'], 'dialogue')
        self.assertNotIn('export_subtitles', managed_vid['echo'])

    def test_import_subtitles_native_and_managed(self):
        import hashlib
        from pathlib import Path

        native_res = self.tools.h3_import_subtitles(
            self.native_target,
            self.native_rev,
            content='1\n00:00:00,500 --> 00:00:02,000\nElena: Hello!\n',
            filename='scene.srt',
            format='srt',
            target_type='dialogue',
            audio_slot='audio4',
            recording_file={'type': 'input', 'subfolder': '', 'filename': 'line.wav'},
        )
        self.assertTrue(native_res['ok'])
        self.assertEqual(native_res['echo']['format'], 'srt')
        self.assertEqual(native_res['echo']['target_type'], 'dialogue')
        self.assertEqual(native_res['echo']['audio_slot'], 'audio4')
        self.assertEqual(native_res['echo']['filename'], 'scene.srt')

        vtt_path = Path(self.directory.name) / 'captions.vtt'
        vtt_bytes = b'\xef\xbb\xbfWEBVTT\r\n\r\n00:00.000 --> 00:01.500\r\nTitle Card\r\n'
        vtt_path.write_bytes(vtt_bytes)
        vtt_sha = hashlib.sha256(vtt_bytes).hexdigest()
        upload_calls = []
        self.host.routes[('POST', '/h3c/api/v1/assets')] = lambda req: (
            upload_calls.append(req) or 201,
            {'id': 'asset_vtt1', 'sha256': vtt_sha, 'media': {'format': 'vtt'}},
        )
        managed_res = self.tools.h3_import_subtitles(
            self.managed_target,
            self.managed_rev,
            path=str(vtt_path),
            format='vtt',
            target_type='timed_text',
            upload_asset=True,
        )
        self.assertTrue(managed_res['ok'])
        self.assertEqual(managed_res['echo']['format'], 'vtt')
        self.assertEqual(managed_res['echo']['target_type'], 'timed_text')
        self.assertEqual(managed_res['echo']['filename'], 'captions.vtt')
        # Exact BOM + CRLF bytes preserved so server source_sha256 matches raw uploaded asset bytes
        self.assertEqual(
            hashlib.sha256(managed_res['echo']['content'].encode('utf-8')).hexdigest(),
            vtt_sha,
        )
        self.assertEqual(managed_res['asset']['id'], 'asset_vtt1')
        self.assertEqual(len(upload_calls), 1)

        # Native target rejects upload_asset=True
        with self.assertRaises(StudioError) as native_upload_err:
            self.tools.h3_import_subtitles(
                self.native_target,
                self.native_rev,
                path=str(vtt_path),
                upload_asset=True,
            )
        self.assertEqual(native_upload_err.exception.code, 'invalid_arguments')

        # Managed target validates expected_revision
        with self.assertRaises(StudioError):
            self.tools.h3_import_subtitles(
                self.managed_target,
                {'bad': 1},
                content='1\n00:00:00,000 --> 00:00:01,000\nHi\n',
            )

        # Directory path rejected before reading
        with self.assertRaises(StudioError) as dir_err:
            self.tools.h3_import_subtitles(
                self.managed_target,
                self.managed_rev,
                path=str(Path(self.directory.name)),
            )
        self.assertEqual(dir_err.exception.code, 'invalid_arguments')

        # If import validation fails on server, upload is NOT called (no orphaned asset)
        upload_calls.clear()
        orig_import_route = self.host.routes[('POST', '/h3c/timeline/import/subtitles')]
        self.host.routes[('POST', '/h3c/timeline/import/subtitles')] = lambda req: (
            400,
            {'ok': False, 'error': 'Invalid subtitle'},
        )
        try:
            with self.assertRaises(StudioError):
                self.tools.h3_import_subtitles(
                    self.managed_target,
                    self.managed_rev,
                    path=str(vtt_path),
                    upload_asset=True,
                )
            self.assertEqual(len(upload_calls), 0)
        finally:
            self.host.routes[('POST', '/h3c/timeline/import/subtitles')] = orig_import_route

    def test_export_stems_and_interchange_forward_range_and_loudness_preset(self):
        native_stems = self.tools.h3_export_stems(
            self.native_target,
            self.native_rev,
            stem_format='wav',
            in_frame=12,
            out_frame=48,
        )
        self.assertEqual(native_stems['echo']['in_frame'], 12)
        self.assertEqual(native_stems['echo']['out_frame'], 48)

        managed_stems = self.tools.h3_export_stems(
            self.managed_target,
            self.managed_rev,
            stem_format='flac',
            in_frame=24,
            out_frame=72,
        )
        self.assertEqual(managed_stems['echo']['kind'], 'stems')
        self.assertEqual(managed_stems['echo']['in_frame'], 24)
        self.assertEqual(managed_stems['echo']['out_frame'], 72)

        native_ic = self.tools.h3_export_interchange(
            self.native_target,
            self.native_rev,
            format='fcpxml',
            include_stems=True,
            stem_format='flac',
            audio_routing='mix',
            generated_gain_db=-1.5,
            soundtrack_gain_db=-3.0,
            audio_clip_protection=False,
            loudness_preset='streaming_14',
            loudness_target_lufs=-15.5,
            in_frame=12,
            out_frame=48,
        )
        self.assertEqual(native_ic['echo']['include_stems'], True)
        self.assertEqual(native_ic['echo']['stem_format'], 'flac')
        self.assertEqual(native_ic['echo']['audio_routing'], 'mix')
        self.assertEqual(native_ic['echo']['generated_gain_db'], -1.5)
        self.assertEqual(native_ic['echo']['soundtrack_gain_db'], -3.0)
        self.assertIs(native_ic['echo']['audio_clip_protection'], False)
        self.assertEqual(native_ic['echo']['loudness_preset'], 'streaming_14')
        self.assertEqual(native_ic['echo']['loudness_target_lufs'], -15.5)
        self.assertEqual(native_ic['echo']['in_frame'], 12)
        self.assertEqual(native_ic['echo']['out_frame'], 48)

        managed_ic = self.tools.h3_export_interchange(
            self.managed_target,
            self.managed_rev,
            format='edl',
            include_stems=False,
            stem_format='flac',
            audio_routing='replace',
            generated_gain_db=-2.0,
            soundtrack_gain_db=-4.0,
            audio_clip_protection=True,
            loudness_preset='streaming_14',
            loudness_target_lufs=-16.0,
            in_frame=24,
            out_frame=72,
        )
        self.assertEqual(managed_ic['echo']['kind'], 'interchange')
        self.assertEqual(managed_ic['echo']['format'], 'edl')
        self.assertEqual(managed_ic['echo']['in_frame'], 24)
        self.assertEqual(managed_ic['echo']['out_frame'], 72)
        for omitted in (
            'stem_format',
            'audio_routing',
            'generated_gain_db',
            'soundtrack_gain_db',
            'audio_clip_protection',
            'room_tone_matching',
            'loudness_preset',
            'loudness_target_lufs',
        ):
            self.assertNotIn(omitted, managed_ic['echo'])

    def test_room_tone_matching_false_forwarded_across_export_tools(self):
        # Default (None) omits room_tone_matching so backend default (True) applies
        default_video = self.tools.h3_timeline_build_video(self.native_target, self.native_rev, quality='master')
        self.assertNotIn('room_tone_matching', default_video['echo'])
        default_stems = self.tools.h3_export_stems(self.native_target, self.native_rev)
        self.assertNotIn('room_tone_matching', default_stems['echo'])
        default_ic = self.tools.h3_export_interchange(self.native_target, self.native_rev, include_stems=True)
        self.assertNotIn('room_tone_matching', default_ic['echo'])

        # Explicit False reaches request bodies on native and managed targets
        native_video = self.tools.h3_timeline_build_video(
            self.native_target, self.native_rev, quality='master', room_tone_matching=False
        )
        self.assertIs(native_video['echo']['room_tone_matching'], False)

        managed_video = self.tools.h3_timeline_build_video(
            self.managed_target, self.managed_rev, quality='draft', room_tone_matching=False
        )
        self.assertEqual(managed_video['echo']['kind'], 'video')
        self.assertIs(managed_video['echo']['room_tone_matching'], False)

        native_stems = self.tools.h3_export_stems(
            self.native_target, self.native_rev, stem_format='wav', room_tone_matching=False
        )
        self.assertIs(native_stems['echo']['room_tone_matching'], False)

        managed_stems = self.tools.h3_export_stems(
            self.managed_target, self.managed_rev, stem_format='flac', room_tone_matching=False
        )
        self.assertEqual(managed_stems['echo']['kind'], 'stems')
        self.assertIs(managed_stems['echo']['room_tone_matching'], False)

        native_ic_with_stems = self.tools.h3_export_interchange(
            self.native_target,
            self.native_rev,
            format='fcpxml',
            include_stems=True,
            room_tone_matching=False,
        )
        self.assertIs(native_ic_with_stems['echo']['include_stems'], True)
        self.assertIs(native_ic_with_stems['echo']['room_tone_matching'], False)

        managed_ic_with_stems = self.tools.h3_export_interchange(
            self.managed_target,
            self.managed_rev,
            format='zip',
            include_stems=True,
            room_tone_matching=False,
        )
        self.assertEqual(managed_ic_with_stems['echo']['kind'], 'interchange')
        self.assertIs(managed_ic_with_stems['echo']['include_stems'], True)
        self.assertIs(managed_ic_with_stems['echo']['room_tone_matching'], False)

        # Omitted when include_stems=False
        native_ic_no_stems = self.tools.h3_export_interchange(
            self.native_target,
            self.native_rev,
            format='fcpxml',
            include_stems=False,
            room_tone_matching=False,
        )
        self.assertNotIn('room_tone_matching', native_ic_no_stems['echo'])


if __name__ == '__main__':
    unittest.main()
