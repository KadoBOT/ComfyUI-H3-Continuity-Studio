import asyncio
import copy
import json
import unittest
from unittest import mock

from h3_continuity import reference_assets, stills


def _entity(eid, kind, name, description, pictures=()):
    return {
        'id': eid,
        'kind': kind,
        'name': name,
        'pictures': list(pictures),
        'description': description,
        'looks': [],
    }


def _doc_with_candidates():
    doc = {
        'version': 1,
        'boxes': [
            {
                'id': 'b1',
                'frames': 22,
                'prompt': 'Mara stands in the courtyard holding the brass lantern.',
                'schedule': {'entities': ['e1', 'e3'], 'place': 'e2'},
            }
        ],
        'bible': {
            'entities': [
                _entity('e1', 'character', 'Mara', 'A traveler in a weathered coat.'),
                _entity('e2', 'place', 'Courtyard', 'A stone courtyard with arches.'),
                _entity('e3', 'prop', 'Lantern', 'A dented brass lantern.'),
            ]
        },
        'reference_preparation': {
            'version': 1,
            'generate': {'cast': True, 'locations': True, 'props': True},
            'assets': [],
            'requests': [],
        },
    }
    rows = {r['key']: r for r in reference_assets.catalog(doc)}
    assets = []
    for idx, key in enumerate(('entity:e1', 'entity:e2', 'entity:e3'), start=1):
        row = rows[key]
        sha = f'{idx}' * 64
        assets.append({
            'key': key,
            'category': row['category'],
            'role': row['role'],
            'input_fingerprint': row['input_fingerprint'],
            'candidates': [{
                'id': f'p{idx}:0',
                'file': {'type': 'output', 'subfolder': 'h3_previews', 'filename': f'ref_{idx}.png'},
                'sha256': sha,
                'input_fingerprint': row['input_fingerprint'],
                'request_id': f'r{idx}',
                'prompt_id': f'p{idx}',
                'batch_index': 0,
                'provenance': {},
            }],
        })
    doc['reference_preparation']['assets'] = assets
    return doc


def _fake_pin(file):
    name = file['filename']
    idx = name.split('_')[1].split('.')[0]
    return {'file': copy.deepcopy(file), 'sha256': idx * 64}


class ReferenceApprovalBatchTest(unittest.TestCase):
    def test_approve_many_approves_multiple_assets_atomically_with_unique_slots(self):
        doc = _doc_with_candidates()
        snapshot = copy.deepcopy(doc)
        approvals = [
            {'asset_key': 'entity:e1', 'candidate_id': 'p1:0', 'expected_revision': 0},
            {'asset_key': 'entity:e2', 'candidate_id': 'p2:0', 'expected_revision': 0},
            {'asset_key': 'entity:e3', 'candidate_id': 'p3:0', 'expected_revision': 0},
        ]
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            updated = reference_assets.approve_many(doc, approvals)

        # Original document is untouched
        self.assertEqual(doc, snapshot)

        slots = [pic['slot'] for pic in updated['pictures']]
        self.assertEqual(slots, ['image17', 'image18', 'image19'])
        by_key = {a['key']: a for a in updated['reference_preparation']['assets']}
        self.assertEqual(by_key['entity:e1']['approved'], {'candidate_id': 'p1:0', 'revision': 1})
        self.assertEqual(by_key['entity:e2']['approved'], {'candidate_id': 'p2:0', 'revision': 1})
        self.assertEqual(by_key['entity:e3']['approved'], {'candidate_id': 'p3:0', 'revision': 1})
        self.assertEqual(by_key['entity:e1']['slot'], 'image17')
        self.assertEqual(by_key['entity:e2']['slot'], 'image18')
        self.assertEqual(by_key['entity:e3']['slot'], 'image19')

        entities = {e['id']: e for e in updated['bible']['entities']}
        self.assertEqual(entities['e1']['pictures'], ['image17'])
        self.assertEqual(entities['e2']['pictures'], ['image18'])
        self.assertEqual(entities['e3']['pictures'], ['image19'])

        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            rows = {r['key']: r for r in reference_assets.catalog(updated)}
        for key in ('entity:e1', 'entity:e2', 'entity:e3'):
            self.assertEqual(rows[key]['status'], 'approved')

    def test_approve_many_reuses_existing_slot_on_outdated_reapproval(self):
        doc = _doc_with_candidates()
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            first = reference_assets.approve(doc, 'entity:e1', 'p1:0', 0)

        # Edit Mara's description -> entity:e1 becomes outdated; add a fresh candidate
        first['bible']['entities'][0]['description'] = 'A traveler in a crimson cloak.'
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            refreshed = {r['key']: r for r in reference_assets.catalog(first)}
        self.assertEqual(refreshed['entity:e1']['status'], 'outdated')
        fresh_fp = refreshed['entity:e1']['input_fingerprint']
        e1_asset = next(a for a in first['reference_preparation']['assets'] if a['key'] == 'entity:e1')
        e1_asset['candidates'].append({
            'id': 'p4:0',
            'file': {'type': 'output', 'subfolder': 'h3_previews', 'filename': 'ref_4.png'},
            'sha256': '4' * 64,
            'input_fingerprint': fresh_fp,
            'request_id': 'r4',
            'prompt_id': 'p4',
            'batch_index': 0,
            'provenance': {},
        })

        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            updated = reference_assets.approve_many(first, [
                {'asset_key': 'entity:e1', 'candidate_id': 'p4:0', 'expected_revision': 1},
                {'asset_key': 'entity:e2', 'candidate_id': 'p2:0', 'expected_revision': 0},
            ])

        by_key = {a['key']: a for a in updated['reference_preparation']['assets']}
        self.assertEqual(by_key['entity:e1']['slot'], 'image17')
        self.assertEqual(by_key['entity:e1']['approved'], {'candidate_id': 'p4:0', 'revision': 2})
        self.assertEqual(by_key['entity:e2']['slot'], 'image18')
        self.assertEqual(by_key['entity:e2']['approved'], {'candidate_id': 'p2:0', 'revision': 1})

    def test_approve_many_rejects_invalid_batches_atomically(self):
        doc = _doc_with_candidates()
        snapshot = copy.deepcopy(doc)

        with self.assertRaisesRegex(ValueError, 'at least one'):
            reference_assets.approve_many(doc, [])

        with self.assertRaisesRegex(ValueError, 'Duplicate reference asset'):
            reference_assets.approve_many(doc, [
                {'asset_key': 'entity:e1', 'candidate_id': 'p1:0', 'expected_revision': 0},
                {'asset_key': 'entity:e1', 'candidate_id': 'p1:0', 'expected_revision': 0},
            ])

        # Stale fingerprint on second item rejects entire batch
        doc['reference_preparation']['assets'][1]['candidates'][0]['input_fingerprint'] = '0' * 64
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            with self.assertRaisesRegex(ValueError, 'Reference design changed'):
                reference_assets.approve_many(doc, [
                    {'asset_key': 'entity:e1', 'candidate_id': 'p1:0', 'expected_revision': 0},
                    {'asset_key': 'entity:e2', 'candidate_id': 'p2:0', 'expected_revision': 0},
                ])
        self.assertEqual(doc['reference_preparation']['assets'][0].get('approved'), None)

        # Revision mismatch on second item rejects entire batch
        doc2 = copy.deepcopy(snapshot)
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            with self.assertRaisesRegex(ValueError, 'Reference approval changed'):
                reference_assets.approve_many(doc2, [
                    {'asset_key': 'entity:e1', 'candidate_id': 'p1:0', 'expected_revision': 0},
                    {'asset_key': 'entity:e2', 'candidate_id': 'p2:0', 'expected_revision': 1},
                ])
        self.assertEqual(doc2, snapshot)

    def test_approve_many_blocks_scene_layout_paired_with_its_source(self):
        doc = _doc_with_candidates()
        rows = {r['key']: r for r in reference_assets.catalog(doc)}
        scene = rows['scene:b1']
        doc['reference_preparation']['assets'].append({
            'key': 'scene:b1',
            'category': 'locations',
            'role': 'scene_layout',
            'input_fingerprint': scene['input_fingerprint'],
            'candidates': [{
                'id': 'p9:0',
                'file': {'type': 'output', 'subfolder': 'h3_previews', 'filename': 'ref_9.png'},
                'sha256': '9' * 64,
                'input_fingerprint': scene['input_fingerprint'],
                'request_id': 'r9',
                'prompt_id': 'p9',
                'batch_index': 0,
                'provenance': {},
            }],
        })
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            with self.assertRaisesRegex(ValueError, 'Approve scene sources before approving composed scene'):
                reference_assets.approve_many(doc, [
                    {'asset_key': 'entity:e2', 'candidate_id': 'p2:0', 'expected_revision': 0},
                    {'asset_key': 'scene:b1', 'candidate_id': 'p9:0', 'expected_revision': 0},
                ])

    def test_route_reference_approve_supports_single_and_batch(self):
        try:
            from h3_continuity import routes
        except ImportError:
            self.skipTest('aiohttp / route runtime dependencies unavailable')

        doc = _doc_with_candidates()

        class _FakeRequest:
            def __init__(self, payload):
                self._payload = payload

            async def json(self):
                return self._payload

        batch_req = _FakeRequest({
            'timeline': json.dumps(doc),
            'approvals': [
                {'asset_key': 'entity:e1', 'candidate_id': 'p1:0', 'expected_revision': 0},
                {'asset_key': 'entity:e2', 'candidate_id': 'p2:0', 'expected_revision': 0},
            ],
        })
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            response = asyncio.run(routes.reference_approve(batch_req))
        self.assertEqual(response.status, 200)
        body = json.loads(response.text)
        self.assertTrue(body['ok'])
        self.assertEqual(body['approved_keys'], ['entity:e1', 'entity:e2'])
        self.assertEqual([p['slot'] for p in body['timeline']['pictures']], ['image17', 'image18'])

        single_req = _FakeRequest({
            'timeline': json.dumps(doc),
            'asset_key': 'entity:e3',
            'candidate_id': 'p3:0',
            'expected_revision': 0,
        })
        with mock.patch.object(stills, 'pin_image', side_effect=_fake_pin):
            single_resp = asyncio.run(routes.reference_approve(single_req))
        self.assertEqual(single_resp.status, 200)
        single_body = json.loads(single_resp.text)
        self.assertTrue(single_body['ok'])
        self.assertEqual([p['slot'] for p in single_body['timeline']['pictures']], ['image17'])


if __name__ == '__main__':
    unittest.main()
