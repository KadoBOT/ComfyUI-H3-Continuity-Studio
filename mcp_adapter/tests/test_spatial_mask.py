import copy
import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import StudioTools, Target, TimelineOperation
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class SpatialMaskMcpTests(unittest.TestCase):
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
            'title': 'Mask Test',
            'sequence': 'mask_seq',
            'settings': {'width': 768, 'height': 448},
            'timeline': {
                'version': 1,
                'boxes': [{'id': 'b1', 'frames': 90, 'prompt': 'Opening'}],
                'bridges': [],
            },
            'extra_widgets': {},
        }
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

    def test_upload_media_mask_posts_to_mask_upload_route(self):
        captured = {}

        def mask_upload(request):
            captured['headers'] = request['headers']
            captured['body'] = request['body']
            return 200, {
                'ok': True,
                'image': {'filename': 'mask_deadbeef.png', 'subfolder': 'h3_previews', 'type': 'output'},
            }

        self.host.routes[('POST', '/h3c/patches/mask-upload')] = mask_upload
        mask_file = Path(self.temp.name) / 'face_mask.png'
        mask_file.write_bytes(b'\x89PNG\r\n\x1a\nfake-mask')

        res = self.tools.h3_upload_media(kind='mask', path=str(mask_file))
        self.assertTrue(res['ok'])
        self.assertEqual(res['image']['filename'], 'mask_deadbeef.png')
        self.assertIn(b'name="mask"', captured['body'])
        self.assertIn(b'face_mask.png', captured['body'])

    def test_timeline_edit_add_and_update_patch_spatial_mask(self):
        mask = {
            'file': {'filename': 'mask_deadbeef.png', 'subfolder': 'h3_previews', 'type': 'output'},
            'feather_px': 16,
            'invert': False,
            'bbox': [0.1, 0.2, 0.4, 0.5],
        }
        res = self.tools.h3_timeline_edit(
            self.target,
            {'project': 1, 'snapshot': 1},
            [
                TimelineOperation(
                    op='add_patch',
                    box_id='b1',
                    patch={
                        'id': 'p1',
                        'kind': 'ai_chunk',
                        'in_frame': 0,
                        'out_frame': 30,
                        'spatial_mask': mask,
                    },
                ),
                TimelineOperation(
                    op='update_patch',
                    box_id='b1',
                    patch_id='p1',
                    patch={
                        'spatial_mask': {
                            **mask,
                            'feather_px': 32,
                            'invert': True,
                        },
                    },
                ),
            ],
        )
        saved = json.loads(res['document_json'])
        saved_patch = saved['timeline']['boxes'][0]['patches'][0]
        self.assertEqual(saved_patch['spatial_mask']['feather_px'], 32)
        self.assertTrue(saved_patch['spatial_mask']['invert'])

        # Invalid spatial_mask must fail validation before hitting the server
        with self.assertRaises(StudioError):
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [
                    TimelineOperation(
                        op='update_patch',
                        box_id='b1',
                        patch_id='p1',
                        patch={
                            'spatial_mask': {
                                'file': {'filename': '../evil.png', 'subfolder': 'h3_previews', 'type': 'output'},
                                'feather_px': 8,
                            },
                        },
                    ),
                ],
            )

        with self.assertRaises(StudioError):
            self.tools.h3_timeline_edit(
                self.target,
                copy.deepcopy(self.rev),
                [
                    TimelineOperation(
                        op='update_patch',
                        box_id='b1',
                        patch_id='p1',
                        patch={
                            'spatial_mask': {
                                'file': {'filename': 'mask_ok.png', 'subfolder': 'h3_previews', 'type': 'output'},
                                'feather_px': 256,
                            },
                        },
                    ),
                ],
            )


if __name__ == '__main__':
    unittest.main()
