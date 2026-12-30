import asyncio
import json
import tempfile
import unittest
from unittest import mock

import torch
from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
from comfy.nested_tensor import NestedTensor
from h3_continuity import extension, nodes, protection, store
from tests.python.test_protection_latent import carried
from tests.python.test_protection_sampling import patcher, run


class ProtectionSaveTest(unittest.TestCase):
    def prepare(self):
        latent,segment,front=carried()
        segment.timeline={'box':'b','details':{'kept':True}}
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        segment.sequence=nodes.SequenceRef('test',self.temp.name,1,None,None,None)
        descriptor=dict(method=protection.METHOD,source_box='a',source_stamp=[1,2])
        with mock.patch.object(protection,'load_anchors',return_value=(front,front,descriptor)):
            model,prepared,owned,info=protection.H3C_ContinuityProtection.execute(patcher(),latent,segment).args
        return model,prepared,owned,segment,latent

    def test_disabled_and_fresh_node_pass_through_without_source_reads(self):
        latent,segment,front=carried();model=object()
        with mock.patch.object(protection,'load_anchors',side_effect=AssertionError('unexpected read')):
            output=protection.H3C_ContinuityProtection.execute(model,latent,segment,False).args
            self.assertEqual(tuple(id(v) for v in output[:3]),tuple(map(id,(model,latent,segment))))
            segment.carried_video=None
            output=protection.H3C_ContinuityProtection.execute(model,latent,segment).args
            self.assertIs(output[2],segment)
            segment.carried_video=front
            segment.protection_source=dict(status='skip',reason='appearance change')
            output=protection.H3C_ContinuityProtection.execute(model,latent,segment).args
            self.assertIs(output[1],latent)
            self.assertIn('appearance change',output[3])

    def test_bridge_replacement_and_layer_pass_through_without_anchor(self):
        latent,segment,front=carried()
        segment.protection_source=None
        model=object()
        with mock.patch.object(protection,'load_anchors',side_effect=AssertionError('unexpected source read')):
            for kind in ('bridge','replacement','layer'):
                segment.timeline={kind:'b'}
                output=protection.H3C_ContinuityProtection.execute(model,latent,segment).args
                self.assertIs(output[0],model)
                self.assertIs(output[1],latent)
                self.assertIs(output[2],segment)

    def test_save_accepts_normal_or_denoised_receipt_only(self):
        model,prepared,owned,original,latent=self.prepare()
        with mock.patch.object(protection,'_current_source'):
            outputs,_=run(model,prepared)
        self.assertIsNot(owned,original)
        self.assertIsNot(owned.timeline,original.timeline)
        self.assertIsNot(owned.timeline['details'],original.timeline['details'])
        for output in outputs:
            descriptor=protection.validate_save(owned,output)
            self.assertEqual(descriptor['method'],protection.METHOD)
        self.assertNotIn('degradation_protection',original.timeline)
        self.assertIsNone(protection.validate_save(original,latent))
        with self.assertRaisesRegex(ValueError,'segment'):
            protection.validate_save(original,outputs[0])
        stale=dict(outputs[0],samples=outputs[0]['samples']+1)
        with self.assertRaisesRegex(ValueError,'output'):
            protection.validate_save(owned,stale)

    def test_save_rejects_pending_failed_stale_or_plain_cached_output_before_writes(self):
        model,prepared,owned,original,latent=self.prepare()
        with mock.patch.object(protection,'_current_source'):
            outputs,_=run(model,prepared)
        cases=[(owned,prepared),(owned,latent),(original,outputs[0])]
        modified=dict(outputs[0],samples=NestedTensor((outputs[0]['samples'].tensors[0].expand(2,-1,-1,-1,-1),
                                                     outputs[0]['samples'].tensors[1].expand(2,-1,-1,-1))))
        cases.append((owned,modified))
        with mock.patch('h3_continuity.timeline_api.service.authorize_sequence',return_value=None), \
                mock.patch.object(nodes.os,'makedirs',side_effect=AssertionError('write before validation')), \
                mock.patch.object(store,'save_segment',side_effect=AssertionError('write before validation')), \
                mock.patch.object(store,'archive_from',side_effect=AssertionError('take move before validation')):
            for segment,result in cases:
                with self.assertRaisesRegex(ValueError,'Protection|protection'):
                    nodes.H3C_SaveSegment.execute(segment,result,24,False,16)
            with mock.patch.object(protection,'_current_source'):
                with self.assertRaises(RuntimeError):run(model,prepared,fail=True)
            with self.assertRaisesRegex(ValueError,'Protection|protection'):
                nodes.H3C_SaveSegment.execute(owned,outputs[0],24,False,16)

    def test_metadata_contains_only_applied_descriptor(self):
        model,prepared,owned,original,latent=self.prepare()
        with mock.patch.object(protection,'_current_source'):
            outputs,_=run(model,prepared)
        with mock.patch('h3_continuity.timeline_api.service.authorize_sequence',return_value=None):
            nodes.H3C_SaveSegment.execute(owned,outputs[1],24,False,16)
        record=store.load_manifest(self.temp.name)['segments'][0]
        self.assertEqual(record['timeline']['degradation_protection']['method'],protection.METHOD)
        raw=json.dumps(record)
        self.assertNotIn('accepted',raw)
        self.assertNotIn('receipt',raw)
        self.assertNotIn('protection_source',raw)
        self.assertNotIn('degradation_protection',original.timeline)

    def test_cached_receipt_roundtrip_and_strict_validate_save_handshake(self):
        import copy
        import os
        from h3_continuity import disk_cache, timing

        seq_dir = tempfile.TemporaryDirectory()
        cache_dir = tempfile.TemporaryDirectory()
        self.addCleanup(seq_dir.cleanup)
        self.addCleanup(cache_dir.cleanup)

        root_tokens = timing.tokens_for_frames(124)
        root_video = torch.randn(1, 24, root_tokens, 4, 4) * 0.4 + 0.1
        root_audio = torch.randn(1, 32, 2, timing.ticks_for_frames(124)) * 0.2
        root_entry = {
            'index': 1, 'stem': 'seg_0001', 'frames': 124, 'context_frames': 0,
            'carried_audio': False, 'latent_width': 64, 'latent_height': 64,
            'video': None, 'audio_sample_rate': None, 'description': 'root',
            'created': '2026-12-29T00:00:01', 'timeline': {'box': 'b1', 'layout': 'v1'},
        }
        store.save_segment(seq_dir.name, root_entry, root_video, root_audio, None)
        store.write_manifest(seq_dir.name, {'segments': [root_entry]})

        def make_segment_and_latent(seed=42):
            with torch.random.fork_rng():
                torch.manual_seed(seed)
                lat, seg, _ = carried()
            seg.sequence = nodes.SequenceRef('test_cached', seq_dir.name, 2, root_entry, root_video, root_audio)
            seg.timeline = {'box': 'b2', 'seed': seed}
            seg.protection_source = dict(
                status='ready', mode='continuation', same_shot=True,
                source=copy.deepcopy(root_entry), context_noise=False, capstone_suppressed='guide',
            )
            return lat, seg

        latent, seg = make_segment_and_latent(42)
        model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
            patcher(), latent, seg, enabled=True, strength=0.70, mode='photometric',
            feature_guard=0.55, tail_noise_aug=0.0, seam_adapter_strength=0.0,
        ).args

        # Incomplete receipt must refuse disk-cache serialization.
        with self.assertRaises(disk_cache.Uncacheable):
            protection.serialize_receipt(owned.protection_receipt, prepared['samples'])

        outputs, _ = run(model, prepared, steps=4)

        # Persist and reload via H3C_DiskCache.
        key = 'b' * 64
        record = {'version': disk_cache.VERSION, 'namespace': 'first_pass', 'key': key, 'graph': 'g', 'keys': {}}
        with mock.patch.object(disk_cache, 'cache_root', lambda: cache_dir.name):
            disk_cache.save('first_pass', key, outputs[0], record)
            self.assertTrue(disk_cache.has('first_pass', key))
            loaded = disk_cache.load('first_pass', key)

        cached_receipt = loaded[protection.RECEIPT_KEY]
        self.assertTrue(cached_receipt.from_cache)
        self.assertTrue(cached_receipt.complete)
        self.assertIn(disk_cache.content_digest(loaded['samples']), cached_receipt.accepted)

        # Fresh unsampled segment from a cache-hit H3C_ContinuityProtection execution validates cleanly.
        latent2, seg2 = make_segment_and_latent(42)
        _, _, owned_fresh, _ = protection.H3C_ContinuityProtection.execute(
            patcher(), latent2, seg2, enabled=True, strength=0.70, mode='photometric',
            feature_guard=0.55, tail_noise_aug=0.0, seam_adapter_strength=0.0,
        ).args
        self.assertFalse(owned_fresh.protection_receipt.complete)
        validated = protection.validate_save(owned_fresh, loaded)
        self.assertEqual(validated, owned.protection_receipt.descriptor)

        # 1. Tampered cached samples must be rejected.
        tampered = dict(loaded, samples=loaded['samples'] + 1)
        with self.assertRaisesRegex(ValueError, 'output|receipt'):
            protection.validate_save(owned_fresh, tampered)

        # 2. Raw Timeline segment (no protection_receipt) must be rejected.
        with self.assertRaisesRegex(ValueError, 'segment'):
            protection.validate_save(seg2, loaded)

        # 3. Live in-memory receipt from a different protection execution (from_cache=False) must be rejected.
        with self.assertRaisesRegex(ValueError, 'segment'):
            protection.validate_save(owned_fresh, outputs[0])

        # 4. Mismatched active protection settings on segment must be rejected.
        for bad_kwargs in (
            dict(strength=0.35),
            dict(mode='full'),
            dict(feature_guard=0.10),
            dict(tail_noise_aug=0.05),
            dict(seam_adapter_strength=0.30),
        ):
            params = dict(enabled=True, strength=0.70, mode='photometric',
                          feature_guard=0.55, tail_noise_aug=0.0, seam_adapter_strength=0.0)
            params.update(bad_kwargs)
            _, _, owned_diff, _ = protection.H3C_ContinuityProtection.execute(
                patcher(), latent2, seg2, **params,
            ).args
            with self.assertRaisesRegex(ValueError, 'settings|segment|Protection'):
                protection.validate_save(owned_diff, loaded)

        # 5. Cross-clip misuse (different carried video / input latent) must be rejected.
        other_lat, other_seg = make_segment_and_latent(99)
        _, _, owned_other, _ = protection.H3C_ContinuityProtection.execute(
            patcher(), other_lat, other_seg, enabled=True, strength=0.70, mode='photometric',
            feature_guard=0.55, tail_noise_aug=0.0, seam_adapter_strength=0.0,
        ).args
        with self.assertRaisesRegex(ValueError, 'segment|settings|Protection'):
            protection.validate_save(owned_other, loaded)

        # 6. Stale root anchor on disk (source_stamp changed after caching) must be rejected.
        lat_path = store._latent_path(seq_dir.name, root_entry)
        st = os.stat(lat_path)
        os.utime(lat_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
        with self.assertRaisesRegex(ValueError, 'source latent changed'):
            protection.validate_save(owned_fresh, loaded)

        # 7. Malformed serialized receipts (wrong version, missing prepared, padded hex, missing samples) are rejected.
        valid_payload = protection.serialize_receipt(owned.protection_receipt, outputs[0]['samples'])
        for bad_patch in (
            {'version': 2},
            {'version': True},
            {'prepared': None},
            {'accepted_digest': 'ab' * 16 + ' ' * 32},
            {'accepted_digest': valid_payload['accepted_digest'].upper()},
        ):
            bad = dict(valid_payload, **bad_patch)
            with self.assertRaises(ValueError):
                protection.deserialize_receipt(bad)
        with self.assertRaises(ValueError):
            disk_cache._validate_spec({'dict': {protection.RECEIPT_KEY: {'protection_receipt': valid_payload}}}, set())
        cached_receipt.prepared = None
        with self.assertRaisesRegex(ValueError, 'settings|segment|Protection'):
            protection.validate_save(owned_fresh, loaded)

    def test_node_schema_and_inventory_are_complete(self):
        cls=protection.H3C_ContinuityProtection
        schema=cls.define_schema()
        self.assertEqual(schema.node_id,'H3C_ContinuityProtection')
        self.assertEqual([v.id for v in schema.inputs],
                         ['model','latent','segment','enabled','strength','mode',
                          'attention_balance','attention_blocks','feature_guard','tail_noise_aug',
                          'seam_adapter_strength','on_context_windows'])
        self.assertIs(next(v for v in schema.inputs if v.id == 'enabled').default, True)
        self.assertAlmostEqual(next(v for v in schema.inputs if v.id == 'strength').default, 0.70)
        mode_in = next(v for v in schema.inputs if v.id == 'mode')
        self.assertEqual(mode_in.default, 'full')
        self.assertEqual(list(mode_in.options), ['full', 'photometric', 'contrast_only', 'wavelet_ot'])
        self.assertEqual(next(v for v in schema.inputs if v.id == 'attention_balance').default, 1.0)
        self.assertAlmostEqual(next(v for v in schema.inputs if v.id == 'feature_guard').default, 0.55)
        self.assertAlmostEqual(next(v for v in schema.inputs if v.id == 'tail_noise_aug').default, 0.0)
        self.assertEqual([v.io_type for v in schema.outputs],['MODEL','LATENT','H3C_SEGMENT','STRING'])
        self.assertIn(cls,asyncio.run(extension.H3ContinuityExtension().get_node_list()))

        latent, segment, front = carried()
        base = patcher()
        base.model.diffusion_model.blocks = range(48)
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        with mock.patch.object(protection, 'load_anchors', return_value=(front, front, descriptor)):
            _, _, _, info = cls.execute(base, latent, segment, feature_guard=0.55, tail_noise_aug=0.06).args
        self.assertIn('Feature guard 0.55 on 8 blocks.', info)
        self.assertIn('Tail noise aug 0.06.', info)

    def test_save_segment_notifies_after_manifest_write_on_all_four_paths(self):
        import sys
        import threading
        import types

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        latent, base_seg, _ = carried()
        video_tensor, audio_tensor = latent['samples'].tensors
        emitted = []

        def lock_is_free(lock):
            result = {}

            def probe():
                acquired = lock.acquire(blocking=False)
                result["free"] = acquired
                if acquired:
                    lock.release()

            t = threading.Thread(target=probe)
            t.start()
            t.join(timeout=5)
            return result.get("free", False)

        class FakePromptServer:
            class _Inst:
                @staticmethod
                def send_sync(event, payload, sid=None):
                    manifest_exists = store.load_manifest(temp.name) is not None
                    emitted.append((event, payload, sid, manifest_exists, lock_is_free(nodes.SEQUENCE_LOCK)))

            instance = _Inst()

        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = FakePromptServer

        def make_seg(index, timeline_record):
            return nodes.SegmentPlan(
                sequence=nodes.SequenceRef("seq_notify", temp.name, index, None, None, None),
                context_frames=base_seg.context_frames,
                carried_ticks=base_seg.carried_ticks,
                frames=base_seg.frames,
                latent_size=base_seg.latent_size,
                carried_video=None,
                carried_audio=None,
                timeline=timeline_record,
            )

        with mock.patch.dict(sys.modules, {"server": fake_server_mod}), \
                mock.patch('h3_continuity.timeline_api.service.authorize_sequence', return_value=None):
            # 1. Normal segment save (execute)
            nodes.H3C_SaveSegment.execute(make_seg(1, {"box": "b1", "seed": 1}), latent, 24, False, 16)
            # 2. Bridge save
            nodes.H3C_SaveSegment.save_bridge(
                make_seg(2, {"bridge": "b2", "seed": 2, "played": 10}),
                video_tensor, audio_tensor, base_seg.frames, 24, 16, None, None, 24000, "", [],
            )
            # 3. Layer save
            nodes.H3C_SaveSegment.save_layer(
                make_seg(1, {"box": "b1", "layer": "layer_2", "seed": 3}),
                video_tensor, audio_tensor, base_seg.frames, 24, 16, None, None, 24000, "", [],
            )
            # 4. Replacement candidate save
            nodes.H3C_SaveSegment.save_replacement(
                make_seg(1, {"replacement": "b1", "seed": 4, "played": 8, "region": [0, 8]}),
                video_tensor, audio_tensor, base_seg.frames, 24, 16, None, None, 24000, "", [],
            )

        self.assertEqual(len(emitted), 4)
        for event, payload, sid, manifest_exists, seq_lock_free in emitted:
            self.assertEqual(event, "h3c-full-video")
            self.assertEqual(payload, {"name": "seq_notify"})
            self.assertIsNone(sid)
            self.assertTrue(manifest_exists)
            self.assertTrue(seq_lock_free, "_notify must run outside SEQUENCE_LOCK")



if __name__=='__main__':unittest.main()
