import copy
import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import StudioTools, Target, TimelineOperation
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class ClipLorasMcpTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = StudioClient(self.host.url, roots=[Path(self.temp.name)])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, Path(self.temp.name))
        self.target = Target(kind='native', project_id='p1', timeline_node='2')
        self.rev = {'project': 1, 'snapshot': 1}
        self.doc = {
            'title': 'LoRA Test',
            'sequence': 'lora_seq',
            'settings': {'width': 768, 'height': 448},
            'timeline': {
                'version': 1,
                'boxes': [
                    {'id': 'b1', 'frames': 48, 'seed': 1, 'prompt': 'Opening'},
                ],
                'bridges': [],
            },
            'extra_widgets': {},
        }
        self.host.routes[('GET', '/h3c/loras')] = (200, {
            'loras': ['style.safetensors', 'motion.safetensors'],
            'entries': [{'name': 'style.safetensors'}, {'name': 'motion.safetensors'}],
            'continuity_weights': [
                {
                    'filename': 'h3_seam_continuity_lora_v1.safetensors',
                    'kind': 'dit_lora',
                    'version': 'v1',
                    'storage': 'bundled',
                    'recipe': 'configs/training/seam_continuity_lora.yaml',
                    'compatible_nodes': ['H3C_ContinuationModel', 'H3C_ClipLoraRouter'],
                    'available': True,
                    'size_bytes': 2528872,
                    'sha256': 'b354ea6c5ead0e6a4d1b160fd0e88bb1ddc728729d3c47a2a52bb51468f5c976',
                    'sha256_verified': True,
                },
                {
                    'filename': 'h3_antiburn_universal_v1.safetensors',
                    'kind': 'dit_lora',
                    'version': 'v1',
                    'storage': 'external',
                    'external_status': 'unpublished',
                    'recipe': 'configs/training/antiburn_universal_lora.yaml',
                    'download_url': None,
                    'storage_note': 'Exceeds the 5 MB bundled git budget; train locally or sync from external release storage.',
                    'compatible_nodes': ['H3C_ContinuationModel', 'H3C_ClipLoraRouter'],
                    'available': False,
                    'size_bytes': None,
                    'sha256': None,
                    'sha256_verified': False,
                },
                {
                    'filename': 'h3_custom_published_v1.safetensors',
                    'kind': 'dit_lora',
                    'version': 'v1',
                    'storage': 'external',
                    'external_status': 'published',
                    'recipe': 'configs/training/custom_published.yaml',
                    'download_url': 'https://example.com/weights/h3_custom_published_v1.safetensors',
                    'storage_note': 'Download into ComfyUI/models/loras/.',
                    'compatible_nodes': ['H3C_ClipLoraRouter'],
                    'available': False,
                    'size_bytes': 8388608,
                    'sha256': 'c' * 64,
                    'sha256_verified': False,
                },
            ],
        })
        self.host.routes[('POST', '/h3c/agent/projects/read')] = lambda r: (200, {
            'target': self.target.wire(),
            'revision': copy.deepcopy(self.rev),
            'document_json': json.dumps(self.doc),
        })

        def save(request):
            body = json.loads(request['body'])
            self.doc = body['document']
            self.rev['project'] += 1
            return 200, {
                'target': self.target.wire(),
                'revision': copy.deepcopy(self.rev),
                'document_json': json.dumps(self.doc),
            }

        self.host.routes[('POST', '/h3c/agent/projects/save')] = save

    def test_h3_list_loras_calls_get_h3c_loras(self):
        result = self.tools.h3_list_loras()
        self.assertEqual(result['loras'], ['style.safetensors', 'motion.safetensors'])
        self.assertEqual(result['entries'], [{'name': 'style.safetensors'}, {'name': 'motion.safetensors'}])
        self.assertEqual(len(result['continuity_weights']), 3)
        self.assertTrue(result['continuity_weights'][0]['available'])
        self.assertTrue(result['continuity_weights'][0]['sha256_verified'])
        self.assertEqual(result['continuity_weights'][0]['recipe'], 'configs/training/seam_continuity_lora.yaml')
        self.assertEqual(result['continuity_weights'][1]['external_status'], 'unpublished')
        self.assertEqual(result['continuity_weights'][1]['recipe'], 'configs/training/antiburn_universal_lora.yaml')
        self.assertIsNone(result['continuity_weights'][1]['download_url'])
        self.assertIn('5 MB', result['continuity_weights'][1]['storage_note'])
        self.assertEqual(result['continuity_weights'][2]['external_status'], 'published')
        self.assertEqual(
            result['continuity_weights'][2]['download_url'],
            'https://example.com/weights/h3_custom_published_v1.safetensors',
        )
        self.assertEqual(result['continuity_weights'][2]['recipe'], 'configs/training/custom_published.yaml')
        self.assertEqual(result['continuity_weights'][2]['storage_note'], 'Download into ComfyUI/models/loras/.')

    def test_set_box_loras_sets_overrides_and_syncs_clip_loras_requires(self):
        self.tools.h3_timeline_edit(
            self.target,
            self.rev,
            [TimelineOperation(
                op='set_box_loras',
                box_id='b1',
                lora_overrides=[
                    {'name': 'style.safetensors', 'strength_model': 0.8, 'strength_clip': 0.5, 'enabled': True},
                ],
            )],
        )
        tl = self.doc['timeline']
        self.assertIn('clip-loras-1', tl['requires'])
        self.assertEqual(
            tl['boxes'][0]['lora_overrides'],
            [{'name': 'style.safetensors', 'strength_model': 0.8, 'strength_clip': 0.5, 'enabled': True}],
        )

        # Clearing overrides removes clip-loras-1 from requires.
        self.tools.h3_timeline_edit(
            self.target,
            self.rev,
            [TimelineOperation(op='set_box_loras', box_id='b1', lora_overrides=[])],
        )
        tl_cleared = self.doc['timeline']
        self.assertNotIn('lora_overrides', tl_cleared['boxes'][0])
        self.assertNotIn('clip-loras-1', tl_cleared.get('requires', []))

    def test_upsert_box_accepts_lora_overrides_and_rejects_invalid_entries(self):
        self.tools.h3_timeline_edit(
            self.target,
            self.rev,
            [TimelineOperation(
                op='upsert_box',
                box_id='b2',
                box={'frames': 48, 'prompt': 'Second shot', 'lora_overrides': [{'name': 'motion.safetensors', 'strength_model': 0.6}]},
            )],
        )
        tl = self.doc['timeline']
        self.assertIn('clip-loras-1', tl['requires'])
        self.assertEqual(
            tl['boxes'][1]['lora_overrides'],
            [{'name': 'motion.safetensors', 'strength_model': 0.6, 'enabled': True}],
        )

        with self.assertRaises(StudioError):
            self.tools.h3_timeline_edit(
                self.target,
                self.rev,
                [TimelineOperation(
                    op='set_box_loras',
                    box_id='b1',
                    lora_overrides=[{'name': '', 'strength_model': 1.0}],
                )],
            )


if __name__ == '__main__':
    unittest.main()
