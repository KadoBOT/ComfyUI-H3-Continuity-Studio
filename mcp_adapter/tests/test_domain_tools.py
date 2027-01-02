import json
import tempfile
import unittest
from pathlib import Path
from pydantic import ValidationError

from h3c_mcp.tools import StudioTools, Target, get_all_mapped_routes, get_tool_definitions
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class DomainTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = StudioClient(self.host.url, roots=[self.root])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, self.root)
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.rev = dict(project=1, snapshot=1)
        self.context = dict(
            name='native',
            project_id='p1',
            timeline={'version': 1, 'boxes': [{'id': 'a', 'frames': 22, 'seed': 1, 'prompt': 'A'}]},
            settings={},
            story_settings={},
            workflow={'ui': {'nodes': []}, 'api': {'2': {'class_type': 'H3C_Timeline', 'inputs': {'timeline': '{}'}}, '9': {'class_type': 'H3C_SaveSegment', 'inputs': {'segment': ['2', 0]}}}},
            prompt={},
            outputs=['9'],
            fields={},
            timeline_node='2',
        )
        self.host.routes[('POST', '/h3c/agent/projects/context')] = lambda r: (200, self.context)

    def route(self, method, path, result=None):
        self.host.routes[(method, path)] = (200, result if result is not None else {'ok': True})

    def test_native_target_uses_project_id_and_rejects_story_node(self):
        self.assertEqual(self.target.wire(), {'kind': 'native', 'project_id': 'p1', 'timeline_node': '2'})
        with self.assertRaises(ValidationError):
            Target(kind='native', project_id='p1', timeline_node='2', story_node='1')

    def test_registry_exposes_all_tools_annotations_and_routes(self):
        defs = get_tool_definitions()
        self.assertEqual(len(defs), 88)
        self.assertTrue(defs['h3_continuity_identity_matrix'].annotations.read_only_hint)
        self.assertFalse(defs['h3_continuity_identity_matrix'].annotations.destructive_hint)
        self.assertTrue(defs['h3_continuity_identity_matrix'].annotations.idempotent_hint)
        self.assertTrue(defs['h3_list_cast_assets'].annotations.read_only_hint)
        self.assertTrue(defs['h3_delete_cast_asset'].annotations.destructive_hint)
        self.assertFalse(defs['h3_import_cast_assets'].annotations.read_only_hint)
        self.assertTrue(defs['h3_list_prompt_presets'].annotations.read_only_hint)
        self.assertTrue(defs['h3_delete_prompt_preset'].annotations.destructive_hint)
        self.assertFalse(defs['h3_delete_prompt_preset'].annotations.idempotent_hint)
        self.assertFalse(defs['h3_apply_prompt_preset'].annotations.read_only_hint)
        self.assertFalse(defs['h3_apply_prompt_preset'].annotations.destructive_hint)
        self.assertTrue(defs['h3_list_loras'].annotations.read_only_hint)
        self.assertTrue(defs['h3_job_status'].annotations.read_only_hint)
        self.assertFalse(defs['h3_job_status'].annotations.destructive_hint)
        self.assertTrue(defs['h3_takes_delete'].annotations.destructive_hint)
        self.assertTrue(defs['h3_export_dataset'].annotations.destructive_hint)
        self.assertFalse(defs['h3_project_export_archive'].annotations.read_only_hint)
        self.assertFalse(defs['h3_project_export_archive'].annotations.destructive_hint)
        self.assertTrue(defs['h3_project_export_archive'].annotations.idempotent_hint)
        self.assertTrue(defs['h3_library_search'].annotations.read_only_hint)
        self.assertTrue(defs['h3_prompt_convert'].annotations.read_only_hint)
        self.assertFalse(defs['h3_prompt_convert'].annotations.destructive_hint)
        self.assertTrue(defs['h3_prompt_convert'].annotations.idempotent_hint)
        self.assertTrue(defs['h3_prompt_convert'].annotations.open_world_hint)
        routes = get_all_mapped_routes()
        self.assertIn('GET /h3c/library/projects', routes)
        self.assertIn('POST /h3c/timeline/import-video', routes)
        self.assertIn('POST /h3c/timeline/flatten', routes)
        self.assertIn('POST /h3c/timeline/export-nle', routes)
        self.assertIn('POST /h3c/prompt/field-assist', routes)
        self.assertIn('POST /h3c/prompts/convert', routes)
        self.assertIn('GET /h3c/prompt-presets', routes)
        self.assertIn('POST /h3c/prompt-presets', routes)
        self.assertIn('POST /h3c/prompt-presets/apply', routes)
        self.assertIn('PUT /h3c/prompt-presets/{id}', routes)
        self.assertIn('DELETE /h3c/prompt-presets/{id}', routes)
        self.assertIn('POST /h3c/projects/{id}/export-dataset', routes)
        self.assertIn('POST /h3c/timeline/identity-matrix', routes)
        self.assertIn('POST /h3c/projects/{id}/checkpoints/{cid}/diff', routes)
        self.assertIn('POST /h3c/projects/{id}/checkpoints/{cid}/cherry-pick', routes)
        self.assertIn('POST /h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend', routes)

    def test_host_tools_need_no_dummy_target_and_filter_nodes(self):
        self.route('GET', '/h3c/api/v1/capabilities', {'profiles': [], 'readiness': {'render': True}})
        self.route('GET', '/h3c/story/keys', {'ok': True, 'hosts': ['api.openai.com']})
        caps = self.tools.h3_capabilities()
        self.assertEqual(caps['configured_llm_hosts'], ['api.openai.com'])

        self.route('GET', '/object_info', {
            'H3C_Timeline': {'name': 'H3C_Timeline'},
            'H3C_SceneMap': {'name': 'H3C_SceneMap'},
            'KSampler': {'name': 'KSampler'},
        })
        h3_only = self.tools.h3_inspect_nodes(prefix='H3C_', names_only=True, limit=1)
        self.assertEqual(h3_only['nodes'], ['H3C_SceneMap'])
        self.assertEqual(h3_only['total'], 2)
        self.assertEqual(h3_only['next_cursor'], '1')

        page2 = self.tools.h3_inspect_nodes(prefix='H3C_', names_only=False, limit=1, cursor='1')
        self.assertIn('H3C_Timeline', page2['nodes'])
        self.assertIsNone(page2['next_cursor'])

        self.route('GET', '/object_info/H3C_Timeline', {'H3C_Timeline': {'input': {}}})
        single = self.tools.h3_inspect_nodes(node='H3C_Timeline')
        self.assertEqual(single['node'], 'H3C_Timeline')

        self.route('GET', '/h3c/refmods', {'entries': [{'name': 'mod1'}]})
        self.assertEqual(self.tools.h3_list_refmods()['entries'][0]['name'], 'mod1')

        self.route('POST', '/h3c/audio/info', {'duration': 4.5, 'sample_rate': 48000})
        self.assertEqual(self.tools.h3_inspect_audio({'filename': 'song.wav'})['sample_rate'], 48000)

    def test_project_and_checkpoint_tools(self):
        self.route('GET', '/h3c/projects/by-sequence/my_seq', {'ok': True, 'project_id': 'p1'})
        self.route('GET', '/h3c/projects?sequence=my_seq', {'projects': [{'id': 'p1'}], 'project_id': 'p1'})
        by_seq = self.tools.h3_list_projects(kind='native', sequence='my_seq')
        self.assertEqual(by_seq['project_id'], 'p1')

        self.route('POST', '/h3c/agent/projects/read', {'target': self.target.wire(), 'revision': self.rev, 'document_json': '{}'})
        self.route('GET', '/h3c/projects/p1', {'project': {'id': 'p1'}, 'checkpoints': [{'id': 'cp1', 'name': 'v1'}]})
        proj = self.tools.h3_get_project(self.target)
        self.assertEqual(proj['checkpoints'], [{'id': 'cp1', 'name': 'v1'}])

        self.route('GET', '/h3c/projects/p1/export', {'format': 'h3c-project-json', 'timeline': {'boxes': [{'seed': 18446744073709551615}]}})
        exported = self.tools.h3_project_export_json('p1')
        self.assertEqual(json.loads(exported['archive_json'])['timeline']['boxes'][0]['seed'], 18446744073709551615)

        captured_dataset_body = {}

        def _export_dataset_handler(req):
            captured_dataset_body.update(json.loads(req['body'].decode()) if req.get('body') else {})
            return (
                200,
                {
                    'ok': True,
                    'format': 'h3c-dataset-v1',
                    'project_id': 'p1',
                    'output_dir': '/out/h3_datasets/lora_v1',
                    'sample_count': 2,
                    'skipped_count': 1,
                    'skipped': [{'source': 'take', 'created': '2026-11-04T07:28:00', 'reason': 'rating_below_min'}],
                },
            )

        self.host.routes[('POST', '/h3c/projects/p1/export-dataset')] = _export_dataset_handler
        ds = self.tools.h3_export_dataset(
            'p1',
            output_dir='lora_v1',
            min_rating=4,
            required_tags=['keeper'],
            excluded_tags=['blurry'],
            active_only=False,
            continuation_only=True,
            include_kinds=['box', 'layer', 'patch'],
            include_partial_patches=True,
            include_video=True,
            include_overlap=True,
            link_mode='hardlink',
            overwrite=False,
        )
        self.assertTrue(ds['ok'])
        self.assertEqual(ds['sample_count'], 2)
        self.assertEqual(ds['output_dir'], '/out/h3_datasets/lora_v1')
        self.assertEqual(ds['skipped'][0]['reason'], 'rating_below_min')
        self.assertEqual(captured_dataset_body['min_rating'], 4)
        self.assertEqual(captured_dataset_body['required_tags'], ['keeper'])
        self.assertEqual(captured_dataset_body['excluded_tags'], ['blurry'])
        self.assertTrue(captured_dataset_body['continuation_only'])
        self.assertTrue(captured_dataset_body['include_lineage_parents'])
        self.assertEqual(captured_dataset_body['include_kinds'], ['box', 'layer', 'patch'])
        self.assertTrue(captured_dataset_body['include_partial_patches'])
        self.assertEqual(captured_dataset_body['link_mode'], 'hardlink')

        self.tools.h3_export_dataset('p1', continuation_only=True, include_lineage_parents=False)
        self.assertFalse(captured_dataset_body['include_lineage_parents'])
        with self.assertRaises(StudioError):
            self.tools.h3_export_dataset('   ')
        with self.assertRaises(StudioError):
            self.tools.h3_export_dataset()
        with self.assertRaises(StudioError):
            self.tools.h3_export_dataset('p1', project_ids=['p1', 'p2'])
        with self.assertRaises(StudioError):
            self.tools.h3_export_dataset(project_ids=['p1', 'p2'], folder='Curated')

        captured_corpus_bodies: list[dict] = []

        def _export_corpus_handler(req):
            body = json.loads(req['body'].decode()) if req.get('body') else {}
            captured_corpus_bodies.append(body)
            return (
                200,
                {
                    'ok': True,
                    'format': 'h3c-dataset-v1',
                    'project_ids': body.get('project_ids') or ['p1', 'p2'],
                    'folder': body.get('folder'),
                    'output_dir': '/out/h3_datasets/corpus_v1',
                    'sample_count': 6,
                    'skipped_count': 1,
                    'splits': {
                        'train_sequences': ['seq_a'],
                        'test_sequences': ['seq_b'],
                        'counts': {'train': 4, 'test': 2},
                    },
                },
            )

        self.host.routes[('POST', '/h3c/datasets/export')] = _export_corpus_handler
        corpus_ds = self.tools.h3_export_dataset(
            project_ids=['p1', 'p2'],
            output_dir='corpus_v1',
            min_rating=4,
            test_fraction=0.3,
            split_seed=7,
        )
        self.assertTrue(corpus_ds['ok'])
        self.assertEqual(corpus_ds['sample_count'], 6)
        self.assertEqual(captured_corpus_bodies[0]['project_ids'], ['p1', 'p2'])
        self.assertEqual(captured_corpus_bodies[0]['test_fraction'], 0.3)
        self.assertEqual(captured_corpus_bodies[0]['split_seed'], 7)

        folder_ds = self.tools.h3_export_dataset(folder='Curated', min_rating=3, dry_run=True)
        self.assertTrue(folder_ds['ok'])
        self.assertEqual(captured_corpus_bodies[1]['folder'], 'Curated')
        self.assertEqual(captured_corpus_bodies[1]['min_rating'], 3)
        self.assertTrue(captured_corpus_bodies[1]['dry_run'])
        self.assertFalse(captured_corpus_bodies[0]['dry_run'])
        self.assertFalse(captured_dataset_body['dry_run'])

        self.tools.h3_export_dataset('p1', dry_run=True)
        self.assertTrue(captured_dataset_body['dry_run'])

        self.route('POST', '/h3c/projects/import', {'project': {'id': 'p3', 'title': 'Imp'}})
        imported = self.tools.h3_project_import_json(exported['archive_json'])
        self.assertEqual(imported['target'], {'kind': 'native', 'project_id': 'p3', 'timeline_node': '1'})

        self.route('POST', '/h3c/projects/p1/duplicate', {'project': {'id': 'p2', 'title': 'Copy'}})
        dup = self.tools.h3_project_manage('duplicate', 'p1', title='Copy', timeline_node='2')
        self.assertEqual(dup['target'], {'kind': 'native', 'project_id': 'p2', 'timeline_node': '2'})

        self.route('DELETE', '/h3c/projects/p2?delete_media=1', {'ok': True})
        self.assertTrue(self.tools.h3_project_manage('delete', 'p2', delete_media=True)['ok'])

        self.route('POST', '/h3c/projects/p1/checkpoints', {'ok': True, 'checkpoint': {'id': 'cp2'}})
        self.assertTrue(self.tools.h3_checkpoints('save', 'p1', name='Save 1', target=self.target, expected_revision=self.rev)['ok'])
        self.route('POST', '/h3c/projects/p1/checkpoints/cp2/restore', {'ok': True})
        self.assertTrue(self.tools.h3_checkpoints('restore', 'p1', checkpoint_id='cp2')['ok'])
        self.route('DELETE', '/h3c/projects/p1/checkpoints/cp2', {'ok': True})
        self.assertTrue(self.tools.h3_checkpoints('delete', 'p1', checkpoint_id='cp2')['ok'])

    def test_library_manager_tools(self):
        self.route('GET', '/h3c/library/projects?q=rain&view=pinned&folder=SciFi&sort=title&dir=asc&include_projects=1', {'projects': [{'id': 'p1'}]})
        res = self.tools.h3_library_search(q='rain', view='pinned', folder='SciFi', sort='title', direction='asc')
        self.assertEqual(res['projects'][0]['id'], 'p1')

        self.route('POST', '/h3c/library/projects/p1/meta', {'ok': True, 'pinned': True})
        self.assertTrue(self.tools.h3_library_update_meta('p1', title='Rain', pinned=True)['ok'])
        with self.assertRaises(StudioError):
            self.tools.h3_library_update_meta('p1')

        self.route('POST', '/h3c/library/projects/p1/trash', {'ok': True})
        self.assertTrue(self.tools.h3_library_lifecycle('trash', ['p1'])['ok'])
        self.route('POST', '/h3c/library/projects/p1/restore', {'ok': True})
        self.assertTrue(self.tools.h3_library_lifecycle('restore', ['p1'])['ok'])
        self.route('POST', '/h3c/library/projects/p1/duplicate', {'ok': True, 'project': {'id': 'p9'}})
        self.assertEqual(self.tools.h3_library_lifecycle('duplicate', ['p1'])['project']['id'], 'p9')
        self.route('POST', '/h3c/library/projects/p1/delete', {'ok': True})
        self.assertTrue(self.tools.h3_library_lifecycle('delete', ['p1'], delete_media=True)['ok'])
        self.route('POST', '/h3c/library/bulk', {'ok': True, 'count': 2})
        self.assertEqual(self.tools.h3_library_lifecycle('move', ['p1', 'p2'], folder='Archive')['count'], 2)

        self.route('POST', '/h3c/library/folders', {'ok': True, 'folders': ['SciFi']})
        self.assertTrue(self.tools.h3_library_folders('create', 'SciFi')['ok'])

    def test_story_settings_includes_chunk_media_mode_and_bible_and_prompt_fields(self):
        self.route('GET', '/h3c/story/templates', {'templates': []})
        self.assertEqual(self.tools.h3_story_templates()['templates'], [])

        self.route('GET', '/h3c/story/settings?project_id=p1&timeline_id=2', {'ok': True, 'settings': {}})
        self.assertTrue(self.tools.h3_story_settings_get(self.target)['ok'])

        self.route('POST', '/h3c/story/settings', {'ok': True, 'settings': {'chunk_media_mode': 'keyframes'}})
        updated = self.tools.h3_story_settings_update(chunk_media_mode='keyframes', target=self.target)
        sent = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(sent['chunk_media_mode'], 'keyframes')
        self.assertEqual(sent['project_id'], 'p1')
        self.assertEqual(updated['settings']['chunk_media_mode'], 'keyframes')

        self.route('POST', '/h3c/timeline/bible', {'ok': True, 'entities': []})
        self.assertTrue(self.tools.h3_story_bible_status(self.target, self.rev)['ok'])
        self.assertTrue(self.tools.h3_story_bible_update('assign', self.target, self.rev, box='a', entity='e1')['ok'])

        self.route('POST', '/h3c/prompts/fields', {'summary': {'shots': 1}})
        pf_raw = self.tools.h3_prompt_fields(prompt='[Shot 1] A.')
        self.assertEqual(pf_raw['summary']['shots'], 1)
        pf_box = self.tools.h3_prompt_fields(target=self.target, expected_revision=self.rev, box='a', layer='v2')
        self.assertEqual(pf_box['summary']['shots'], 1)

    def test_takes_stills_scene_maps_build_flatten_and_media_tools(self):
        # Takes
        self.route('POST', '/h3c/timeline/takes', {'ok': True, 'box': {'takes': []}})
        self.assertTrue(self.tools.h3_takes_list(self.target, box='a', expected_revision=self.rev)['ok'])
        self.route('POST', '/h3c/timeline/takes/use', {'ok': True})
        self.assertTrue(self.tools.h3_takes_use(self.target, self.rev, box='a', take='takes/t1')['ok'])
        self.route('POST', '/h3c/timeline/takes/clear', {'ok': True})
        self.assertTrue(self.tools.h3_takes_clear(self.target, self.rev, box='a')['ok'])
        self.route('POST', '/h3c/timeline/takes/rate', {'ok': True})
        self.assertTrue(self.tools.h3_takes_rate(self.target, self.rev, created='2026-11-08T10:00:00', rating=4, tag='keeper')['ok'])
        self.route('POST', '/h3c/timeline/takes/delete', {'ok': True, 'count': 1})
        self.tools.h3_takes_delete(self.target, self.rev, scope='current', box='a')
        self.assertFalse(json.loads(self.host.requests[-1]['body'])['apply'])
        self.tools.h3_takes_delete(self.target, self.rev, scope='current', box='a', dry_run=False)
        self.assertTrue(json.loads(self.host.requests[-1]['body'])['apply'])

        # Managed take cleanup stays blocked
        managed = Target(kind='managed', id='m1')
        with self.assertRaises(StudioError):
            self.tools.h3_takes_delete(managed, {'project': 1}, scope='other')
        with self.assertRaises(StudioError):
            self.tools.h3_takes_rate(managed, {'project': 1}, created='2026-01-01', rating=3)

        # Stills, references, image descriptions, scene maps
        self.route('POST', '/h3c/stills/sources', {'ok': True, 'sources': []})
        self.assertTrue(self.tools.h3_stills_sources(self.target, self.rev, box='a')['ok'])
        self.route('POST', '/h3c/stills/pin', {'ok': True, 'sha256': 'a' * 64})
        self.assertTrue(self.tools.h3_stills_pin({'filename': 'x.png'})['ok'])
        self.route('POST', '/h3c/reference-assets/catalog', {'ok': True, 'assets': []})
        self.assertTrue(self.tools.h3_references_catalog(self.target, self.rev)['ok'])
        self.route('POST', '/h3c/reference-assets/prepare', {'ok': True, 'prompt_id': 'p'})
        self.assertTrue(self.tools.h3_references_prepare(self.target, self.rev, 'k', 'fp', 'prompt', {'version': 2})['ok'])
        self.route('POST', '/h3c/reference-assets/approve', {'ok': True, 'timeline': {}, 'approved_keys': ['k1', 'k2']})
        self.assertTrue(self.tools.h3_references_approve(self.target, self.rev, 'k', 'c1', 0)['ok'])
        batch_res = self.tools.h3_references_approve(
            self.target,
            self.rev,
            approvals=[
                {'asset_key': 'k1', 'candidate_id': 'c1', 'approval_revision': 0},
                {'asset_key': 'k2', 'candidate_id': 'c2', 'approval_revision': 1},
            ],
        )
        self.assertTrue(batch_res['ok'])
        self.assertEqual(
            json.loads(self.host.requests[-1]['body'])['approvals'],
            [
                {'asset_key': 'k1', 'candidate_id': 'c1', 'expected_revision': 0},
                {'asset_key': 'k2', 'candidate_id': 'c2', 'expected_revision': 1},
            ],
        )
        with self.assertRaises(StudioError):
            self.tools.h3_references_approve(self.target, self.rev, approvals=[])
        with self.assertRaises(StudioError):
            self.tools.h3_references_approve(
                self.target,
                self.rev,
                asset_key='k1',
                candidate_id='c1',
                approval_revision=0,
                approvals=[{'asset_key': 'k1', 'candidate_id': 'c1', 'approval_revision': 0}],
            )
        with self.assertRaises(StudioError):
            self.tools.h3_references_approve(self.target, self.rev)
        self.route('POST', '/h3c/still-prompts/instructions', {'ok': True, 'instructions': '...'})
        self.assertTrue(self.tools.h3_still_prompt_instructions(self.target, self.rev)['ok'])
        self.route('POST', '/h3c/images/description', {'ok': True, 'description': 'A lighthouse'})
        self.assertEqual(self.tools.h3_image_description_read('read', file={'filename': 'x.png'})['description'], 'A lighthouse')
        self.assertTrue(self.tools.h3_image_description_update('edit', file={'filename': 'x.png'}, description='Updated')['ok'])
        self.route('GET', '/h3c/scene-map/images', {'images': ['bg.png']})
        self.assertEqual(self.tools.h3_scene_map_images()['images'], ['bg.png'])
        self.route('POST', '/h3c/scene-map/preview', {'ok': True, 'video': {'mode': 'flf2va'}})
        self.assertEqual(self.tools.h3_scene_map_preview(self.target, self.rev, box='a')['video']['mode'], 'flf2va')

        # Timeline status, regeneration, build, flatten, extract frame, upload/import/download
        self.route('POST', '/h3c/timeline/status', {'ok': True, 'boxes': []})
        st = self.tools.h3_timeline_status(self.target, self.rev)
        self.assertEqual(st['kind'], 'native')
        self.route('GET', '/h3c/api/v1/projects/m1', {'id': 'm1', 'revision': 1, 'status': {'full_video': {'id': 'art1'}}})
        mst = self.tools.h3_timeline_status(managed)
        self.assertEqual(mst['kind'], 'managed')
        self.assertEqual(mst['status']['full_video']['id'], 'art1')

        self.route('POST', '/h3c/timeline/regeneration', {'ok': True, 'needs_rebuild': False})
        self.assertFalse(self.tools.h3_timeline_regeneration(self.target, self.rev, box='a')['needs_rebuild'])

        self.route('POST', '/h3c/timeline/video/build', {'ok': True, 'quality': 'master'})
        self.assertEqual(self.tools.h3_timeline_build_video(self.target, self.rev, quality='master')['quality'], 'master')

        self.route('POST', '/h3c/timeline/flatten', {'ok': True, 'mode': 'instant'})
        self.assertEqual(self.tools.h3_timeline_flatten(self.target, self.rev, box='a')['mode'], 'instant')

        self.route('POST', '/h3c/patches/extract-frame', {'ok': True, 'file': {'filename': 'f0.png'}, 'frame': 0})
        self.assertEqual(self.tools.h3_extract_frame(self.target, self.rev, box='a', frame=0)['frame'], 0)

        img = self.root / 'guide.png'
        img.write_bytes(b'\x89PNG\r\n\x1a\n1234')
        self.route('POST', '/h3c/stills/import', {'ok': True, 'file': {'filename': 'guide.png'}})
        self.assertTrue(self.tools.h3_upload_media(str(img), kind='still', scope='native')['ok'])
        self.route('POST', '/upload/image', {'name': 'guide.png', 'type': 'input'})
        self.assertEqual(self.tools.h3_upload_media(str(img), kind='picture', scope='native')['name'], 'guide.png')

        vid = self.root / 'ext.mp4'
        vid.write_bytes(b'video-data')
        self.route('POST', '/h3c/timeline/import-video', {'ok': True, 'entry': {'stem': 's', 'played_frames': 48}})
        self.route('POST', '/h3c/agent/projects/read', {'target': self.target.wire(), 'revision': self.rev, 'document_json': json.dumps({'timeline': {'version': 1, 'boxes': []}})})
        self.route('POST', '/h3c/agent/projects/save', {'target': self.target.wire(), 'revision': {'project': 2, 'snapshot': 1}, 'document_json': '{}'})
        imp = self.tools.h3_import_video(str(vid), self.target, self.rev, box_id='imp1', add_to_timeline=True)
        self.assertTrue(imp['ok'])
        self.assertEqual(imp['saved_project']['revision']['project'], 2)

        self.host.routes[('GET', '/view?filename=out.mp4&subfolder=&type=output')] = (200, b'mp4bytes', {'Content-Type': 'video/mp4'})
        dl = self.tools.h3_download_media(str(self.root / 'out.mp4'), filename='out.mp4')
        self.assertEqual(dl['size'], 8)

    def test_story_draft_bridge_forwards_join_bridge_params(self):
        self.route('POST', '/h3c/story/bridge-draft', {'ok': True, 'prompt': 'Whip pan right into the sunlit kitchen.'})
        cam = {
            'movement_id': 'move-whip-pan',
            'variant_id': 'whip-right',
            'movement': 'Whip-pan',
            'direction': 'right',
            'speed': 'fast',
            'amplitude': 'large',
        }
        res = self.tools.h3_story_draft(
            kind='bridge',
            target=self.target,
            expected_revision=self.rev,
            instruction='Sweep smoothly from bar to kitchen',
            before_box_id='a',
            after_box_id='b',
            bridge_mode='edit',
            left_frames=18,
            right_frames=19,
            camera=cam,
            seam_mode='motion_blur',
            audio_mode='keep_original',
        )
        self.assertTrue(res['ok'])
        posted = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(posted['before_box_id'], 'a')
        self.assertEqual(posted['after_box_id'], 'b')
        self.assertEqual(posted['bridge_mode'], 'edit')
        self.assertEqual(posted['left_frames'], 18)
        self.assertEqual(posted['right_frames'], 19)
        self.assertEqual(posted['camera'], cam)
        self.assertEqual(posted['seam_mode'], 'motion_blur')
        self.assertEqual(posted['audio_mode'], 'keep_original')
        self.assertNotIn('bridge_frames', posted)

        res_flf = self.tools.h3_story_draft(
            kind='bridge',
            target=self.target,
            expected_revision=self.rev,
            before_box_id='a',
            after_box_id='b',
            bridge_mode='flf2va',
            bridge_frames=37,
            seam_mode='rack_focus',
        )
        self.assertTrue(res_flf['ok'])
        posted_flf = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(posted_flf['bridge_mode'], 'flf2va')
        self.assertEqual(posted_flf['bridge_frames'], 37)
        self.assertEqual(posted_flf['seam_mode'], 'rack_focus')
        self.assertNotIn('left_frames', posted_flf)
        self.assertNotIn('right_frames', posted_flf)
        self.assertNotIn('audio_mode', posted_flf)

        with self.assertRaises(StudioError) as err:
            self.tools.h3_story_draft(
                kind='bridge',
                target=self.target,
                expected_revision=self.rev,
                before_box_id='a',
                after_box_id='b',
                bridge_mode='edit',
                audio_mode='invalid_audio_mode',
            )
        self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_h3_prompt_convert_posts_to_convert_route_for_deterministic_and_ai_modes(self):
        reply = {
            'ok': True,
            'mode': 'deterministic',
            'prompt_spec': {'version': 1, 'advanced': True, 'shots': [{'number': 1}]},
            'compiled_prompt': 'integrated_multimodal_description:\n[Shot 1] Test.',
            'warnings': [],
            'notes': [],
            'dropped_narratives': [],
            'unparsed_prose_shots': [],
        }
        self.route('POST', '/h3c/prompts/convert', reply)
        det = self.tools.h3_prompt_convert(
            mode='deterministic',
            prompt='[Shot 1] A.',
            advanced=True,
            carry_ms=500,
        )
        self.assertTrue(det['ok'])
        self.assertEqual(det['prompt_spec']['version'], 1)
        posted_det = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(posted_det['mode'], 'deterministic')
        self.assertEqual(posted_det['prompt'], '[Shot 1] A.')
        self.assertIs(posted_det['advanced'], True)
        self.assertEqual(posted_det['carry_ms'], 500)

        ai_reply = {**reply, 'mode': 'ai'}
        self.route('POST', '/h3c/prompts/convert', ai_reply)
        ai = self.tools.h3_prompt_convert(
            mode='ai',
            target=self.target,
            expected_revision=self.rev,
            box_id='a',
            layer_id='l2',
            advanced=False,
            tags=[{'token': '@image1', 'kind': 'image'}],
        )
        self.assertEqual(ai['mode'], 'ai')
        posted_ai = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(posted_ai['mode'], 'ai')
        self.assertEqual(posted_ai['box'], 'a')
        self.assertEqual(posted_ai['layer'], 'l2')
        self.assertIs(posted_ai['advanced'], False)
        self.assertEqual(posted_ai['tags'], [{'token': '@image1', 'kind': 'image'}])
        self.assertIn('timeline', posted_ai)
        self.assertEqual(posted_ai['project_id'], 'p1')
        self.assertEqual(posted_ai['timeline_id'], '2')

        # Invalid argument combinations raise StudioError(code='invalid_arguments')
        for bad_kwargs in (
            {},
            {'prompt': '[Shot 1] A.', 'box_id': 'a', 'target': self.target, 'expected_revision': self.rev},
            {'box_id': 'a'},
            {'prompt': '[Shot 1] A.', 'carry_ms': -1},
        ):
            with self.subTest(bad_kwargs=bad_kwargs):
                with self.assertRaises(StudioError) as err:
                    self.tools.h3_prompt_convert(**bad_kwargs)
                self.assertEqual(err.exception.code, 'invalid_arguments')

    def test_h3_prompt_fields_and_assist_forward_prompt_spec_and_field_path(self):
        spec = {
            'version': 1,
            'advanced': True,
            'shots': [{'number': 1, 'action_chain': {'primary_action': 'Nadia sprints'}}],
        }
        self.route('POST', '/h3c/prompts/fields', {
            'mode': 'structured',
            'prompt_spec': spec,
            'compiled_prompt': 'integrated_multimodal_description:\n[Shot 1] Nadia sprints.',
            'warnings': [{'code': 'camera_height_clash', 'severity': 'warning', 'shot': 1, 'path': 'shots[0].camera_chain.position', 'message': 'Clash'}],
            'summary': {'shots': 1},
        })
        pf_spec = self.tools.h3_prompt_fields(prompt_spec=spec)
        self.assertEqual(pf_spec['mode'], 'structured')
        self.assertEqual(pf_spec['prompt_spec'], spec)
        self.assertEqual(len(pf_spec['warnings']), 1)
        posted_pf = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(posted_pf['prompt_spec'], spec)

        with self.assertRaises(StudioError) as pf_err:
            self.tools.h3_prompt_fields(prompt='raw', prompt_spec=spec)
        self.assertEqual(pf_err.exception.code, 'invalid_arguments')

        # h3_prompt_assist forwards explicit prompt_spec and field_path
        self.route('POST', '/h3c/prompt/field-assist', {'ok': True, 'value': 'She drives three paces down-alley.'})
        fa = self.tools.h3_prompt_assist(
            kind='field',
            mode='enhance',
            field_key='displacement',
            field_path='shots[0].action_chain.displacement',
            prompt_spec=spec,
        )
        self.assertTrue(fa['ok'])
        posted_fa = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(posted_fa['field_path'], 'shots[0].action_chain.displacement')
        self.assertEqual(posted_fa['prompt_spec'], spec)

        # h3_prompt_assist auto-hydrates prompt_spec from target box when omitted
        self.context['timeline']['boxes'][0]['prompt_spec'] = spec
        self.route('POST', '/h3c/prompt/block-assist', {'ok': True, 'fields': {'displacement': 'Three quick strides.'}})
        ba = self.tools.h3_prompt_assist(
            kind='block',
            mode='generate',
            block_key='action',
            scope='shot',
            shot_number=1,
            target=self.target,
            expected_revision=self.rev,
            box_id='a',
        )
        self.assertTrue(ba['ok'])
        posted_ba = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(posted_ba['prompt_spec'], spec)

    def test_h3_story_bible_update_preserves_prompt_specs_delta(self):
        spec_delta = {'version': 1, 'advanced': False, 'shots': [{'number': 1}]}
        self.route('POST', '/h3c/timeline/bible', {
            'ok': True,
            'prompts': {'a': 'subject_definitions:\n<Subject 1> is Mara'},
            'prompt_specs': {'a': spec_delta},
            'casts': {'a': {'<Subject 1>': 'e1'}},
            'schedules': {'a': {'entities': ['e1'], 'place': None}},
            'subject': '<Subject 1>',
            'changed': True,
        })
        res = self.tools.h3_story_bible_update('assign', self.target, self.rev, box='a', entity='e1')
        self.assertTrue(res['ok'])
        self.assertEqual(res['prompt_specs'], {'a': spec_delta})

    def test_prompt_preset_tools_list_save_and_delete(self):
        self.route(
            'GET',
            '/h3c/prompt-presets?scope=builtin&q=golden&category=look',
            {'ok': True, 'presets': [{'id': 'builtin:warm-golden-hour', 'title': 'Warm Golden Hour'}]},
        )
        listed = self.tools.h3_list_prompt_presets(q='golden', category='look', scope='builtin')
        self.assertTrue(listed['ok'])
        self.assertIn('q=golden', self.host.requests[-1]['path'])
        self.assertIn('scope=builtin', self.host.requests[-1]['path'])

        self.route('POST', '/h3c/prompt-presets', {'ok': True, 'preset': {'id': 'preset_1', 'title': 'Warm Cinema'}})
        created = self.tools.h3_save_prompt_preset(
            title='Warm Cinema',
            fields={'style': '35mm film', 'lighting': {'lighting': 'Golden hour'}},
            category='look',
            description='Warm look',
        )
        self.assertEqual(created['preset']['id'], 'preset_1')
        self.assertEqual(self.host.requests[-1]['method'], 'POST')

        self.route('PUT', '/h3c/prompt-presets/preset_1', {'ok': True, 'preset': {'id': 'preset_1', 'title': 'Warm Cinema v2'}})
        updated = self.tools.h3_save_prompt_preset(
            title='Warm Cinema v2',
            fields={'style': '35mm anamorphic'},
            preset_id='preset_1',
        )
        self.assertEqual(updated['preset']['title'], 'Warm Cinema v2')
        self.assertEqual(self.host.requests[-1]['method'], 'PUT')
        put_body = json.loads(self.host.requests[-1]['body'])
        self.assertNotIn('category', put_body)
        self.assertNotIn('description', put_body)

        self.route('DELETE', '/h3c/prompt-presets/preset_1', {'ok': True, 'deleted': True, 'id': 'preset_1'})
        deleted = self.tools.h3_delete_prompt_preset('preset_1')
        self.assertTrue(deleted['deleted'])
        self.assertEqual(self.host.requests[-1]['method'], 'DELETE')

        with self.assertRaises(StudioError):
            self.tools.h3_save_prompt_preset(title=' ', fields={'style': 'film'})
        with self.assertRaises(StudioError):
            self.tools.h3_save_prompt_preset(title='Empty Look')
        with self.assertRaises(StudioError):
            self.tools.h3_delete_prompt_preset(' ')

    def test_prompt_preset_moodboard_save_and_apply_native_and_managed(self):
        self.route(
            'POST',
            '/h3c/prompt-presets',
            {
                'ok': True,
                'preset': {
                    'id': 'preset_mood_1',
                    'title': 'Neon Moodboard',
                    'style_images': [{'filename': 'img_01_ref.png', 'media_url': '/h3c/prompt-presets/preset_mood_1/media/img_01_ref.png'}],
                    'clip_loras': [{'name': 'neon_style.safetensors', 'strength_model': 0.75, 'enabled': True}],
                },
            },
        )
        saved_mb = self.tools.h3_save_prompt_preset(
            title='Neon Moodboard',
            style_images=[{'file': {'filename': 'ref.png', 'subfolder': '', 'type': 'input'}, 'title': 'Neon Ref'}],
            clip_loras=[{'name': 'neon_style.safetensors', 'strength_model': 0.75, 'enabled': True}],
        )
        self.assertEqual(saved_mb['preset']['id'], 'preset_mood_1')
        post_body = json.loads(self.host.requests[-1]['body'])
        self.assertEqual(len(post_body['style_images']), 1)
        self.assertEqual(post_body['clip_loras'][0]['name'], 'neon_style.safetensors')

        # Native target apply
        native_doc = {
            'timeline': {
                'boxes': [{'id': 'b1', 'prompt': 'Mara stands by window.'}],
                'pictures': [],
            }
        }
        self.route('POST', '/h3c/agent/projects/read', {'revision': {'project': 3}, 'document_json': json.dumps(native_doc)})
        self.route(
            'POST',
            '/h3c/prompt-presets/apply',
            {
                'ok': True,
                'timeline': {
                    'boxes': [{'id': 'b1', 'prompt': 'Mara stands by window.\nStyle: Neon', 'lora_overrides': [{'name': 'neon_style.safetensors', 'strength_model': 0.75, 'enabled': True}]}],
                    'pictures': [{'slot': 'image17', 'file': {'filename': 'look_01_ref.png', 'subfolder': 'h3c_preset_imports', 'type': 'input'}, 'title': 'Neon Ref'}],
                },
                'applied_box_ids': ['b1'],
                'assigned_slots': ['image17'],
                'imported_pictures': [{'slot': 'image17', 'title': 'Neon Ref'}],
                'missing_loras': ['neon_style.safetensors'],
            },
        )
        self.route('POST', '/h3c/agent/projects/save', {'revision': {'project': 4}})
        applied = self.tools.h3_apply_prompt_preset(
            preset_id='preset_mood_1',
            target=self.target,
            expected_revision={'project': 3},
            box_ids=['b1'],
        )
        self.assertTrue(applied['ok'])
        self.assertEqual(applied['assigned_slots'], ['image17'])
        self.assertEqual(applied['applied_box_ids'], ['b1'])
        self.assertEqual(applied['missing_loras'], ['neon_style.safetensors'])

        # Revision conflict check
        with self.assertRaises(StudioError) as ctx:
            self.tools.h3_apply_prompt_preset(
                preset_id='preset_mood_1',
                target=self.target,
                expected_revision={'project': 99},
            )
        self.assertEqual(ctx.exception.code, 'revision_conflict')
