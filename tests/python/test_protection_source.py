import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import torch
from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import nodes, protection, store, timeline


def parsed(boxes=None, **extra):
    return timeline.parse(json.dumps(dict(version=1, boxes=boxes or [
        dict(id='a', frames=90, prompt='Room', seed=1),
        dict(id='b', frames=85, prompt='Continue', seed=2),
        dict(id='c', frames=85, prompt='Continue', seed=3)], **extra)))


def entry(index, box):
    return dict(index=index, stem=f'seg_{index:04}', created='take1', frames=90, context_frames=0,
                latent_width=64, latent_height=64, timeline=dict(box=box, layout='layout1'))


class ProtectionSourceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        self.entries = {1: entry(1, 'a'), 2: entry(2, 'b')}
        self.video = torch.arange(1*24*27*4*4, dtype=torch.float32).reshape(1, 24, 27, 4, 4)
        store.save_segment(self.folder, self.entries[1], self.video, torch.zeros(1, 32, 2, 150), None)
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(self.entries.values())))

    def info(self, document=None, index=1, entries=None, guides=(), ending=0):
        return protection.source_info(document or parsed(), index, self.entries if entries is None else entries,
                                      lambda i, e: True, guides, ending)

    def segment(self, info):
        sequence = nodes.SequenceRef('test', self.folder, 2, self.entries[1], None, None)
        return nodes.SegmentPlan(sequence, 39, 0, 124, (4, 4), torch.zeros(1, 24, 12, 4, 4), None,
                                 protection_source=info)

    def test_tracks_choose_the_playback_chain_not_array_or_manifest_one(self):
        boxes = [dict(id='b', track='v1', start=90, frames=85, exact=True, prompt='b'),
                 dict(id='other', track='v2', start=0, frames=90, exact=True, prompt='other'),
                 dict(id='a', track='v1', start=0, frames=90, exact=True, prompt='a')]
        doc = parsed(boxes, requires=['timeline-tracks-1'], tracks=[
            dict(id='v1', type='video', name='One'), dict(id='v2', type='video', name='Two')])
        entries = {2: entry(2, 'other'), 3: entry(3, 'a')}
        info = self.info(doc, 0, entries)
        self.assertEqual(info['status'], 'ready')
        self.assertEqual(info['source']['timeline']['box'], 'a')
        entries[3]['timeline']['layout'] = 'changed'
        self.assertEqual(info['source']['timeline']['layout'], 'layout1')

    def test_cut_or_gap_resets_anchor(self):
        doc = parsed()
        doc.boxes[1].cut = True
        self.assertEqual(self.info(doc, 1)['status'], 'skip')
        self.assertEqual(self.info(doc, 2)['source']['timeline']['box'], 'b')
        boxes = [dict(id='a', track='v1', start=0, frames=90, exact=True, prompt='a'),
                 dict(id='b', track='v1', start=120, frames=85, exact=True, prompt='b')]
        doc = parsed(boxes, requires=['timeline-tracks-1'], tracks=[dict(id='v1', type='video', name='One')])
        self.assertEqual(self.info(doc, 1)['status'], 'skip')

    def test_in_chain_plate_change_resets_root_for_subsequent_continuations(self):
        doc = parsed()
        doc.boxes[1].plate_changes = [dict(frame=17)]
        # The plate-change box itself skips so it is not pulled toward pre-change lighting/appearance.
        self.assertEqual(self.info(doc, 1)['status'], 'skip')
        # Subsequent continuations reset their clean root to the plate-change box (same_shot=True).
        inf_c = self.info(doc, 2)
        self.assertEqual(inf_c['status'], 'ready')
        self.assertEqual((inf_c['mode'], inf_c['same_shot'], inf_c['source']['timeline']['box']),
                         ('continuation', True, 'b'))
        # Same for in-chain new_scene without cut: resets root to box 1 for subsequent continuations.
        doc.boxes[1].plate_changes = []
        doc.boxes[1].new_scene = True
        self.assertEqual(self.info(doc, 1)['status'], 'skip')
        inf_c2 = self.info(doc, 2)
        self.assertEqual((inf_c2['status'], inf_c2['same_shot'], inf_c2['source']['timeline']['box']),
                         ('ready', True, 'b'))
        # A cut with memory='off' still skips.
        doc.boxes[2].cut = True
        self.assertEqual(self.info(doc, 2)['status'], 'skip')
        # A same-scene cut with memory='scene' after in-chain appearance reset anchors to the reset box.
        doc.boxes[2].memory = 'scene'
        inf_c3 = self.info(doc, 2)
        self.assertEqual((inf_c3['status'], inf_c3['mode'], inf_c3['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'b'))

    def test_legacy_graph_defers_missing_source_failure(self):
        with mock.patch.object(store, 'load_video_window', side_effect=AssertionError('unexpected read')):
            info = self.info(entries={})
            self.assertEqual(info['status'], 'error')
            self.assertEqual(self.info(index=0)['status'], 'skip')
        with self.assertRaisesRegex(ValueError, 'source'):
            protection.load_anchors(self.segment(info))

    def test_loads_only_two_original_slices_and_caps_inside_played_endpoint(self):
        info = self.info()
        with mock.patch.object(store, 'load_video_window', wraps=store.load_video_window) as load:
            front, back, descriptor = protection.load_anchors(self.segment(info))
        self.assertEqual(load.call_count, 2)
        self.assertTrue(torch.equal(front, self.video[:, :, :1]))
        self.assertTrue(torch.equal(back, self.video[:, :, 25:26]))
        self.assertEqual(descriptor['source_box'], 'a')
        self.assertIn('source_digest', descriptor)
        self.entries[1]['played'] = 20
        store.write_manifest(self.folder, dict(version=1, segments=list(self.entries.values())))
        _, back, _ = protection.load_anchors(self.segment(self.info()))
        self.assertTrue(torch.equal(back, self.video[:, :, 5:6]))

    def test_take_change_rejects_prepared_source(self):
        info = self.info()
        self.entries[1]['created'] = 'take2'
        store.write_manifest(self.folder, dict(version=1, segments=list(self.entries.values())))
        with self.assertRaisesRegex(ValueError, 'source.*changed'):
            protection.load_anchors(self.segment(info))

    def test_stale_missing_wrong_geometry_and_bad_source_fail_when_loaded(self):
        doc = parsed()
        info = protection.source_info(doc, 1, self.entries, lambda i,e: False, (), 0)
        with self.assertRaisesRegex(ValueError, 'source'):
            protection.load_anchors(self.segment(info))
        segment = self.segment(self.info())
        segment.latent_size = (8, 8)
        with self.assertRaisesRegex(ValueError, 'resolution'):
            protection.load_anchors(segment)
        Path(self.folder, 'seg_0001.safetensors').unlink()
        with self.assertRaisesRegex(ValueError, 'source'):
            protection.load_anchors(self.segment(self.info()))

    def test_ending_and_authored_guides_suppress_capstone_not_front(self):
        doc = parsed()
        doc.boxes[1].last = 'image1'
        # While box c continues box b, box b's preserved last slot is disabled and does NOT suppress capstone protection.
        self.assertEqual(self.info(doc)['capstone_suppressed'], '')
        # Once box c is a cut, box b's authored last slot is active and suppresses capstone protection.
        doc.boxes[2].cut = True
        for info in (self.info(ending=39), self.info(guides=[(60, 'guide.png')]), self.info(doc)):
            front, back, descriptor = protection.load_anchors(self.segment(info))
            self.assertIsNotNone(front)
            self.assertIsNone(back)
            self.assertTrue(descriptor['capstone_suppressed'])
        self.assertFalse(self.info()['context_noise'])
        self.assertTrue(self.info(parsed(context_noise=True))['context_noise'])

    def test_cut_memory_traces_clean_scene_root_and_resets_at_new_scene(self):
        # a (pre-dawn kitchen, fresh) -> b (cont) -> c (cut, same scene) -> d (cont of c)
        # -> e (new_scene flashback, mem off)
        # -> f (sunlit morning kitchen: new_scene + selected -> c): MUST start fresh root, NOT anchor to a!
        # -> g (cont of f) -> h (cut, same scene as f)
        boxes = [
            dict(id='a', frames=90, prompt='Pre-dawn kitchen', seed=1),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Cut kitchen', seed=3, cut=True, memory='scene'),
            dict(id='d', frames=85, prompt='Continue cut', seed=4),
            dict(id='e', frames=90, prompt='Hospital flashback', seed=5, cut=True, new_scene=True, memory='off'),
            dict(id='f', frames=90, prompt='Sunlit morning kitchen', seed=6, cut=True, new_scene=True,
                 memory='selected', memories=[dict(box='c', frame=20)]),
            dict(id='g', frames=85, prompt='Continue morning kitchen', seed=7),
            dict(id='h', frames=90, prompt='Low angle morning kitchen', seed=8, cut=True, memory='scene'),
        ]
        doc = parsed(boxes)
        entries = {i + 1: entry(i + 1, bx['id']) for i, bx in enumerate(boxes)}
        self.assertEqual(self.info(doc, 0, entries)['status'], 'skip')
        inf_b = self.info(doc, 1, entries)
        self.assertEqual((inf_b['mode'], inf_b['same_shot'], inf_b['source']['timeline']['box']), ('continuation', True, 'a'))
        inf_c = self.info(doc, 2, entries)
        self.assertEqual((inf_c['mode'], inf_c['same_shot'], inf_c['source']['timeline']['box']), ('cut_memory', False, 'a'))
        inf_d = self.info(doc, 3, entries)
        self.assertEqual((inf_d['mode'], inf_d['same_shot'], inf_d['source']['timeline']['box']), ('continuation', False, 'a'))
        self.assertEqual(self.info(doc, 4, entries)['status'], 'skip')
        # new_scene=True with selected memory starts a fresh lighting root instead of poisoning with pre-dawn 'a'.
        self.assertEqual(self.info(doc, 5, entries)['status'], 'skip')
        # Subsequent continuation and same-scene cut anchor to the new morning kitchen root 'f'.
        inf_g = self.info(doc, 6, entries)
        self.assertEqual((inf_g['mode'], inf_g['same_shot'], inf_g['source']['timeline']['box']), ('continuation', True, 'f'))
        inf_h = self.info(doc, 7, entries)
        self.assertEqual((inf_h['mode'], inf_h['same_shot'], inf_h['source']['timeline']['box']), ('cut_memory', False, 'f'))

        # Cross-arc cast memory (e.g. blue-hour rooftop 'a' -> cutaway 'e' -> golden sunrise rooftop 'r' with cast memory):
        # new_scene=True must NEVER inherit blue-hour 'a' via character-first cast memory; subsequent boxes anchor to 'r'.
        doc_cast = parsed([
            dict(id='a', frames=90, prompt='Blue-hour rooftop', seed=1),
            dict(id='e', frames=90, prompt='Indoor cutaway', seed=2, cut=True, new_scene=True, memory='off'),
            dict(id='r', frames=90, prompt='Golden sunrise rooftop', seed=3, cut=True, new_scene=True, memory='cast'),
            dict(id='s', frames=85, prompt='Continue golden rooftop', seed=4),
            dict(id='t', frames=90, prompt='Cut golden rooftop', seed=5, cut=True, memory='scene'),
        ])
        entries_cast = {i + 1: entry(i + 1, bx.id) for i, bx in enumerate(doc_cast.boxes)}
        with mock.patch.object(protection.timeline, 'memory_sources', return_value=[(1, 0, 'prev'), (0, 20, 'showing hero')]):
            self.assertEqual(self.info(doc_cast, 2, entries_cast)['status'], 'skip')
        inf_s = self.info(doc_cast, 3, entries_cast)
        self.assertEqual((inf_s['mode'], inf_s['same_shot'], inf_s['source']['timeline']['box']), ('continuation', True, 'r'))
        inf_t = self.info(doc_cast, 4, entries_cast)
        self.assertEqual((inf_t['mode'], inf_t['same_shot'], inf_t['source']['timeline']['box']), ('cut_memory', False, 'r'))

        # new_scene=True with memory='scene' also starts a fresh lighting root.
        doc_scene_ns = parsed([
            dict(id='a', frames=90, prompt='Night room', seed=1),
            dict(id='b', frames=90, prompt='Bright exterior', seed=2, cut=True, new_scene=True, memory='scene'),
            dict(id='c', frames=85, prompt='Continue bright', seed=3),
        ])
        entries_ns = {i + 1: entry(i + 1, bx.id) for i, bx in enumerate(doc_scene_ns.boxes)}
        self.assertEqual(self.info(doc_scene_ns, 1, entries_ns)['status'], 'skip')
        inf_c_ns = self.info(doc_scene_ns, 2, entries_ns)
        self.assertEqual((inf_c_ns['mode'], inf_c_ns['same_shot'], inf_c_ns['source']['timeline']['box']), ('continuation', True, 'b'))

    def test_selected_memory_same_scene_return_cut_resolves_across_flashback(self):
        # Kitchen b001 -> b002 (cont) -> b003 (same-scene cut) -> b009 (flashback, new_scene=True)
        # -> b010 (return cut: new_scene=False, memory='selected' -> b001)
        # -> b011 (cont of b010) -> b012 (same-scene cut, memory='scene') -> b013 (same-scene cut, memory='scene_tail')
        boxes = [
            dict(id='b001', frames=90, prompt='Kitchen establishing', seed=1),
            dict(id='b002', frames=85, prompt='Kitchen continue', seed=2),
            dict(id='b003', frames=90, prompt='Kitchen angle 2', seed=3, cut=True, memory='scene'),
            dict(id='b009', frames=90, prompt='Hospital flashback', seed=4, cut=True, new_scene=True, memory='off'),
            dict(id='b010', frames=90, prompt='Return to kitchen', seed=5, cut=True, new_scene=False,
                 memory='selected', memories=[dict(box='b001', frame=0)]),
            dict(id='b011', frames=85, prompt='Continue returned kitchen', seed=6),
            dict(id='b012', frames=90, prompt='Returned kitchen cut', seed=7, cut=True, memory='scene'),
            dict(id='b013', frames=90, prompt='Returned kitchen tail cut', seed=8, cut=True, memory='scene_tail'),
        ]
        doc = parsed(boxes)
        entries = {i + 1: entry(i + 1, bx['id']) for i, bx in enumerate(boxes)}
        # Flashback starts a fresh root.
        self.assertEqual(self.info(doc, 3, entries)['status'], 'skip')
        # Cross-flashback selected return anchors back to kitchen root b001, not flashback b009.
        inf_ret = self.info(doc, 4, entries)
        self.assertEqual((inf_ret['status'], inf_ret['mode'], inf_ret['same_shot'], inf_ret['source']['timeline']['box']),
                         ('ready', 'cut_memory', False, 'b001'))
        # Post-return continuation inherits b001 (same_shot=False across the cut).
        inf_cont = self.info(doc, 5, entries)
        self.assertEqual((inf_cont['status'], inf_cont['mode'], inf_cont['same_shot'], inf_cont['source']['timeline']['box']),
                         ('ready', 'continuation', False, 'b001'))
        # Post-return same-scene cuts stop at b010 boundary and resolve to b001 instead of scanning to b009.
        for idx in (6, 7):
            inf_cut = self.info(doc, idx, entries)
            self.assertEqual((inf_cut['status'], inf_cut['mode'], inf_cut['same_shot'], inf_cut['source']['timeline']['box']),
                             ('ready', 'cut_memory', False, 'b001'))

        # Returning via an intermediate shot (b003) still traces back to clean root b001.
        doc.boxes[4].memories = [dict(box='b003', frame=20)]
        inf_via_mid = self.info(doc, 4, entries)
        self.assertEqual((inf_via_mid['status'], inf_via_mid['mode'], inf_via_mid['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'b001'))

    def test_selected_memory_return_cut_edge_cases_and_appearance_reset_targets(self):
        # Target is an appearance-reset box (plate_changes): anchor directly to it instead of recursing past it.
        boxes = [
            dict(id='a', frames=90, prompt='Pre-change room', seed=1),
            dict(id='b', frames=90, prompt='After plate change', seed=2, cut=True, memory='scene'),
            dict(id='c', frames=85, prompt='Continue after change', seed=3),
            dict(id='d', frames=90, prompt='Flashback', seed=4, cut=True, new_scene=True, memory='off'),
            dict(id='e', frames=90, prompt='Return to plate-change box', seed=5, cut=True, new_scene=False,
                 memory='selected', memories=[dict(box='b', frame=20)]),
            dict(id='f', frames=90, prompt='Return to post-change continuation', seed=6, cut=True, new_scene=False,
                 memory='selected', memories=[dict(box='c', frame=10)]),
        ]
        doc = parsed(boxes)
        doc.boxes[1].plate_changes = [dict(frame=17)]
        entries = {i + 1: entry(i + 1, bx['id']) for i, bx in enumerate(boxes)}
        inf_e = self.info(doc, 4, entries)
        self.assertEqual((inf_e['status'], inf_e['mode'], inf_e['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'b'))
        inf_f = self.info(doc, 5, entries)
        self.assertEqual((inf_f['status'], inf_f['mode'], inf_f['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'b'))

        # Empty memories (or no valid earlier box) falls back to the backward track_indices scan.
        fb_boxes = [
            dict(id='a', frames=90, prompt='Kitchen', seed=1),
            dict(id='b', frames=90, prompt='Flashback', seed=2, cut=True, new_scene=True, memory='off'),
            dict(id='c', frames=90, prompt='Selected empty', seed=3, cut=True, new_scene=False,
                 memory='selected', memories=[]),
            dict(id='d', frames=90, prompt='Next scene cut', seed=4, cut=True, memory='scene'),
        ]
        doc_fb = parsed(fb_boxes)
        entries_fb = {i + 1: entry(i + 1, bx['id']) for i, bx in enumerate(fb_boxes)}
        inf_c = self.info(doc_fb, 2, entries_fb)
        self.assertEqual((inf_c['status'], inf_c['mode'], inf_c['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'b'))
        inf_d = self.info(doc_fb, 3, entries_fb)
        self.assertEqual((inf_d['status'], inf_d['mode'], inf_d['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'b'))

        # Later-box reference is ignored and falls back to the backward scan.
        doc_fb.boxes[2].memories = [dict(box='d', frame=0)]
        inf_c_later = self.info(doc_fb, 2, entries_fb)
        self.assertEqual((inf_c_later['status'], inf_c_later['mode'], inf_c_later['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'b'))

        # Multi-track out-of-array-order selected return resolves by timeline start time, not array order.
        mt_boxes = [
            dict(id='ret', track='v1', start=180, frames=90, exact=True, prompt='Return', seed=3,
                 cut=True, new_scene=False, memory='selected', memories=[dict(box='root', frame=10)]),
            dict(id='flash', track='v1', start=90, frames=90, exact=True, prompt='Flashback', seed=2,
                 cut=True, new_scene=True, memory='off'),
            dict(id='root', track='v1', start=0, frames=90, exact=True, prompt='Kitchen', seed=1),
        ]
        doc_mt = parsed(mt_boxes, requires=['timeline-tracks-1'], tracks=[dict(id='v1', type='video', name='One')])
        entries_mt = {i + 1: entry(i + 1, bx['id']) for i, bx in enumerate(mt_boxes)}
        inf_mt = self.info(doc_mt, 0, entries_mt)
        self.assertEqual((inf_mt['status'], inf_mt['mode'], inf_mt['source']['timeline']['box']),
                         ('ready', 'cut_memory', 'root'))

    def test_load_anchor_clip_uses_exit_tail_only_for_same_shot_continuations(self):
        doc = parsed([
            dict(id='a', frames=90, prompt='Kitchen', seed=1),
            dict(id='b', frames=85, prompt='Cont', seed=2),
            dict(id='c', frames=90, prompt='Cut', seed=3, cut=True, memory='scene'),
            dict(id='d', frames=85, prompt='Post-cut cont', seed=4),
        ])
        entries = {1: entry(1, 'a'), 2: entry(2, 'b'), 3: entry(3, 'c'), 4: entry(4, 'd')}
        inf_b = self.info(doc, 1, entries)
        anc_b, off_b = protection.load_anchor_clip(self.segment(inf_b))
        self.assertEqual(off_b, 27 - protection.TAIL_ANCHOR_TOKENS)
        self.assertTrue(torch.equal(anc_b, self.video[:, :, off_b:]))
        for idx in (2, 3):
            seg = self.segment(self.info(doc, idx, entries))
            anc, off = protection.load_anchor_clip(seg)
            self.assertEqual(off, 0)
            self.assertTrue(torch.equal(anc, self.video))

    def test_load_anchor_clip_tight_token_count_excludes_dropped_trailing_frames(self):
        # Exact box generated 39 frames (12 tokens) but played only 25 frames:
        # frames_for_tokens(7)=22 < 25, frames_for_tokens(8)=26 >= 25 => must load only 8 tokens (not 12).
        short_video = torch.arange(1 * 24 * 12 * 4 * 4, dtype=torch.float32).reshape(1, 24, 12, 4, 4)
        e1 = dict(index=1, stem='seg_0001', created='take1', frames=39, context_frames=0, played=25,
                  latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout1'))
        store.save_segment(self.folder, e1, short_video, torch.zeros(1, 32, 2, 65), None)
        entries = {1: e1, 2: entry(2, 'c')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))
        doc = parsed([
            dict(id='a', frames=25, exact=True, prompt='Exact box', seed=1),
            dict(id='c', frames=90, prompt='Same-scene cut', seed=2, cut=True, memory='scene'),
        ])
        inf_c = self.info(doc, 1, entries)
        anc, off = protection.load_anchor_clip(self.segment(inf_c))
        self.assertEqual(off, 0)
        self.assertEqual(anc.shape[2], 8)
        self.assertTrue(torch.equal(anc, short_video[:, :, :8]))

    def test_cut_memory_accepts_outdated_saved_native_root_but_rejects_missing_latents(self):
        doc = parsed([
            dict(id='a', frames=90, prompt='Kitchen', seed=1),
            dict(id='b', frames=90, prompt='Same-scene cut', seed=2, cut=True, memory='scene_tail'),
        ])
        # Outdated scene root (is_done=False) with saved native latents on disk still anchors cut_memory.
        info = protection.source_info(doc, 1, self.entries, lambda i, e: False, (), 0, folder=self.folder)
        self.assertEqual(info['status'], 'ready')
        self.assertEqual(info['mode'], 'cut_memory')
        front, back, descriptor = protection.load_anchors(self.segment(info))
        self.assertIsNotNone(front)
        self.assertIsNone(back)
        self.assertEqual(descriptor['source_box'], 'a')

        # Imported scene root with is_done=False still skips cleanly.
        imp_entries = {1: {**self.entries[1], 'imported': True}}
        imp_info = protection.source_info(doc, 1, imp_entries, lambda i, e: False, (), 0, folder=self.folder)
        self.assertEqual(imp_info['status'], 'skip')

        # Deleting the native scene root's latents returns error (not a false "Imported clip" skip).
        Path(self.folder, 'seg_0001.safetensors').unlink()
        missing_info = protection.source_info(doc, 1, self.entries, lambda i, e: False, (), 0, folder=self.folder)
        self.assertEqual(missing_info['status'], 'error')

    def test_pinned_archived_root_take_resolves_from_takes_and_bypasses_is_done(self):
        import datetime
        t1 = '2026-11-30T01:00:00'
        t2 = '2026-11-30T01:05:00'
        v_old = torch.full((1, 24, 27, 4, 4), 1.5, dtype=torch.float32)
        v_new = torch.full((1, 24, 27, 4, 4), 9.5, dtype=torch.float32)
        e1_old = dict(index=1, stem='seg_0001', created=t1, frames=90, context_frames=0,
                      latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_old'))
        store.save_segment(self.folder, e1_old, v_old, torch.zeros(1, 32, 2, 150), None)
        now = datetime.datetime(2026, 11, 30, 1, 5, 0)
        rel_t1 = store.move_take(self.folder, 'seg_0001', now)

        e1_new = dict(index=1, stem='seg_0001', created=t2, frames=90, context_frames=0,
                      latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_new'))
        store.save_segment(self.folder, e1_new, v_new, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e1_new, 2: entry(2, 'b'), 3: entry(3, 'c')}
        manifest = dict(
            version=1, name='test', segments=list(entries.values()),
            takes=[dict(index=1, archived=now.isoformat(timespec='seconds'), folder=rel_t1)],
        )
        store.write_manifest(self.folder, manifest)

        doc = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, source_take=t1),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Same-scene cut', seed=3, cut=True, memory='scene'),
        ], requires=['clip-edits-1'])

        # Even with is_done returning False and a newer take in manifest, pinned archived take wins.
        for idx, expected_mode in ((1, 'continuation'), (2, 'cut_memory')):
            info = protection.source_info(doc, idx, entries, lambda i, e: False, (), 0, folder=self.folder)
            self.assertEqual(info['status'], 'ready')
            self.assertEqual(info['mode'], expected_mode)
            self.assertEqual(info['source']['created'], t1)
            self.assertIn('source_dir', info)
            self.assertTrue(info['source_dir'].endswith(rel_t1))
            front, back, desc = protection.load_anchors(self.segment(info))
            self.assertEqual(desc['source_created'], t1)
            self.assertTrue(torch.equal(front, v_old[:, :, :1]))
            if expected_mode == 'continuation':
                self.assertTrue(torch.equal(back, v_old[:, :, 25:26]))
            anc, off = protection.load_anchor_clip(self.segment(info), desc)
            self.assertTrue(torch.equal(anc, v_old[:, :, off:off + anc.shape[2]]))

        # Missing pinned take returns error.
        doc_missing = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, source_take='2026-11-30T99:99:99'),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        err_info = protection.source_info(doc_missing, 1, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual(err_info['status'], 'error')

    def test_split_clip_with_pinned_archived_take_and_trim_bounds(self):
        import datetime
        t1 = '2026-11-30T02:00:00'
        t2 = '2026-11-30T02:05:00'
        # 124 frames = 37 tokens (0..36): distinct per-token values to verify slice indices.
        v_old = torch.arange(37, dtype=torch.float32).view(1, 1, 37, 1, 1).expand(1, 24, 37, 4, 4).clone()
        v_new = torch.full((1, 24, 37, 4, 4), -99.0, dtype=torch.float32)
        e1_old = dict(index=1, stem='seg_0001', created=t1, frames=124, context_frames=0,
                      latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_old'))
        store.save_segment(self.folder, e1_old, v_old, torch.zeros(1, 32, 2, 207), None)
        now = datetime.datetime(2026, 11, 30, 2, 5, 0)
        rel_t1 = store.move_take(self.folder, 'seg_0001', now)

        e1_new = dict(index=1, stem='seg_0001', created=t2, frames=124, context_frames=0,
                      latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_new'))
        store.save_segment(self.folder, e1_new, v_new, torch.zeros(1, 32, 2, 207), None)
        entries = {1: e1_new, 2: entry(2, 'a_r'), 3: entry(3, 'c')}
        store.write_manifest(self.folder, dict(
            version=1, name='test', segments=list(entries.values()),
            takes=[dict(index=1, archived=now.isoformat(timespec='seconds'), folder=rel_t1)],
        ))

        # Split right half `a_r` pins archived take `t1` from `source_box='a'` with visible span [60, 124).
        doc = parsed([
            dict(id='a', frames=124, prompt='Left', seed=1, trim_out=60),
            dict(id='a_r', frames=124, prompt='Right', seed=1, cut=True, new_scene=True,
                 trim_in=60, trim_out=124, source_take=t1, source_box='a'),
            dict(id='c', frames=85, prompt='Continue right half', seed=2),
        ], requires=['clip-edits-1'])

        info = protection.source_info(doc, 2, entries, lambda i, e: False, (), 0, folder=self.folder)
        self.assertEqual(info['status'], 'ready')
        self.assertEqual(info['source']['created'], t1)
        self.assertEqual((info['trim_in'], info['trim_end']), (60, 124))
        self.assertIn('source_dir', info)

        front, back, desc = protection.load_anchors(self.segment(info))
        # ceil(60 / 17) = 4 -> frame 68 -> slot 20; (124 - 1) // 17 = 7 -> frame 119 -> slot 35.
        self.assertTrue(torch.equal(front, v_old[:, :, 20:21]))
        self.assertTrue(torch.equal(back, v_old[:, :, 35:36]))
        self.assertEqual((desc['trim_in'], desc['trim_end']), (60, 124))

        anc, off = protection.load_anchor_clip(self.segment(info), desc)
        # Visible span [60, 124) -> grid_start=20 (frame 68), end_tok=37; same_shot tail = last 12 tokens [25, 37).
        self.assertGreaterEqual(off, 20)
        self.assertEqual(off + anc.shape[2], 37)
        self.assertTrue(torch.equal(anc, v_old[:, :, off:off + anc.shape[2]]))

    def test_trimmed_root_clamps_anchors_to_visible_grid_and_updates_digest(self):
        # 90 frames = 27 tokens (0..26).
        doc_untrimmed = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Same-scene cut', seed=3, cut=True, memory='scene'),
        ])
        doc_trimmed = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, trim_in=10, trim_out=70),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Same-scene cut', seed=3, cut=True, memory='scene'),
        ], requires=['clip-edits-1'])
        doc_trimmed_2 = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, trim_in=10, trim_out=72),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Same-scene cut', seed=3, cut=True, memory='scene'),
        ], requires=['clip-edits-1'])
        entries = {1: self.entries[1], 2: self.entries[2], 3: entry(3, 'c')}

        info_u = self.info(doc_untrimmed, 1, entries)
        _, _, desc_u = protection.load_anchors(self.segment(info_u))

        info_t = self.info(doc_trimmed, 1, entries)
        self.assertEqual((info_t['trim_in'], info_t['trim_end'], info_t['base_frames']), (10, 70, 90))
        front_t, back_t, desc_t = protection.load_anchors(self.segment(info_t))
        # trim_in=10 -> ceil(10/17)=1 -> slot 5 (frame 17); trim_out=70 -> 69//17=4 -> slot 20 (frame 68).
        self.assertTrue(torch.equal(front_t, self.video[:, :, 5:6]))
        self.assertTrue(torch.equal(back_t, self.video[:, :, 20:21]))
        self.assertEqual((desc_t['trim_in'], desc_t['trim_end']), (10, 70))
        self.assertNotEqual(desc_t['source_digest'], desc_u['source_digest'])

        # Changing trim_out from 70 to 72 keeps the same front/cap slots (5, 20) yet MUST change source_digest.
        info_t2 = self.info(doc_trimmed_2, 1, entries)
        _, _, desc_t2 = protection.load_anchors(self.segment(info_t2))
        self.assertNotEqual(desc_t2['source_digest'], desc_t['source_digest'])

        # Cut memory loads full visible anchor_video strictly inside [10, 70):
        # grid_start=5 (frame 17), frames_for_tokens(21)=69 <= 70, frames_for_tokens(22)=73 > 70 -> [5, 21).
        info_cut = self.info(doc_trimmed, 2, entries)
        anc_cut, off_cut = protection.load_anchor_clip(self.segment(info_cut))
        self.assertEqual(off_cut, 5)
        self.assertEqual(anc_cut.shape[2], 16)
        self.assertTrue(torch.equal(anc_cut, self.video[:, :, 5:21]))

    def test_imported_root_falls_back_to_earliest_rendered_native_clip(self):
        imp0 = dict(index=1, stem='seg_0001', created='imp0', frames=72, context_frames=0,
                    imported=True, has_latents=False, timeline=dict(box='imp0', imported=True))
        nat1 = dict(index=2, stem='seg_0002', created='nat1', frames=90, context_frames=39, played=51,
                    latent_width=64, latent_height=64, timeline=dict(box='nat1', layout='l1'))
        nat2 = dict(index=3, stem='seg_0003', created='nat2', frames=90, context_frames=39, played=51,
                    latent_width=64, latent_height=64, timeline=dict(box='nat2', layout='l2'))
        nat3 = dict(index=4, stem='seg_0004', created='nat3', frames=90, context_frames=39, played=51,
                    latent_width=64, latent_height=64, timeline=dict(box='nat3', layout='l3'))
        cut4 = dict(index=5, stem='seg_0005', created='cut4', frames=90, context_frames=0,
                    latent_width=64, latent_height=64, timeline=dict(box='cut4', layout='l4'))
        for e in (nat1, nat2, nat3, cut4):
            store.save_segment(self.folder, e, self.video, torch.zeros(1, 32, 2, 150), None)
        entries = {1: imp0, 2: nat1, 3: nat2, 4: nat3, 5: cut4}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))

        doc = parsed([
            dict(id='imp0', frames=72, exact=True, cut=True, imported=True, import_name='clip.mp4'),
            dict(id='nat1', frames=51, prompt='Continue 1', seed=1),
            dict(id='nat2', frames=51, prompt='Continue 2', seed=2),
            dict(id='nat3', frames=51, prompt='Continue 3', seed=3),
            dict(id='cut4', frames=90, prompt='Same-scene cut', seed=4, cut=True, memory='scene'),
        ], requires=['imported-videos-1'])

        # First native clip after imported root still skips.
        inf1 = protection.source_info(doc, 1, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual(inf1['status'], 'skip')

        # Second & third native continuations anchor to nat1 (same_shot=True).
        for idx in (2, 3):
            inf = protection.source_info(doc, idx, entries, lambda i, e: True, (), 0, folder=self.folder)
            self.assertEqual(inf['status'], 'ready')
            self.assertEqual(inf['mode'], 'continuation')
            self.assertTrue(inf['same_shot'])
            self.assertEqual(inf['source']['timeline']['box'], 'nat1')

        # Subsequent same-scene cut also anchors to nat1 (mode='cut_memory', same_shot=False).
        inf4 = protection.source_info(doc, 4, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual(inf4['status'], 'ready')
        self.assertEqual(inf4['mode'], 'cut_memory')
        self.assertFalse(inf4['same_shot'])
        self.assertEqual(inf4['source']['timeline']['box'], 'nat1')

        # If nat1 is not rendered yet, nat2 has no earlier rendered native clip and skips.
        inf2_unrendered = protection.source_info(doc, 2, {1: imp0}, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual(inf2_unrendered['status'], 'skip')

    def test_imported_root_chain_fallback_after_selected_memory_and_cross_track(self):
        imp0 = dict(index=1, stem='seg_0001', created='imp0', frames=72, context_frames=0,
                    imported=True, has_latents=False, timeline=dict(box='imp0', imported=True))
        cut1 = dict(index=2, stem='seg_0002', created='cut1', frames=90, context_frames=0,
                    latent_width=64, latent_height=64, timeline=dict(box='cut1', layout='l1'))
        nat2 = dict(index=3, stem='seg_0003', created='nat2', frames=90, context_frames=39, played=51,
                    latent_width=64, latent_height=64, timeline=dict(box='nat2', layout='l2'))
        for e in (cut1, nat2):
            store.save_segment(self.folder, e, self.video, torch.zeros(1, 32, 2, 150), None)
        entries = {1: imp0, 2: cut1, 3: nat2}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))

        # Same-track: imp0 -> cut1 (memory='selected' -> imp0) -> nat2 (continues cut1).
        doc_sel = parsed([
            dict(id='imp0', frames=72, exact=True, cut=True, imported=True, import_name='clip.mp4'),
            dict(id='cut1', frames=90, prompt='Selected cut', seed=1, cut=True, new_scene=False,
                 memory='selected', memories=[dict(box='imp0', frame=0)]),
            dict(id='nat2', frames=51, prompt='Continue cut1', seed=2),
        ], requires=['imported-videos-1'])
        self.assertEqual(
            protection.source_info(doc_sel, 1, entries, lambda i, e: True, (), 0, folder=self.folder)['status'],
            'skip',
        )
        inf_sel = protection.source_info(doc_sel, 2, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual((inf_sel['status'], inf_sel['mode'], inf_sel['same_shot'], inf_sel['source']['timeline']['box']),
                         ('ready', 'continuation', True, 'cut1'))

        # Cross-track: imp0 on v1, cut1 (memory='selected' -> imp0) and nat2 on v2.
        doc_xt = parsed([
            dict(id='imp0', track='v1', start=0, frames=72, exact=True, cut=True, imported=True, import_name='clip.mp4'),
            dict(id='cut1', track='v2', start=72, frames=90, exact=True, prompt='Cross-track cut', seed=1,
                 cut=True, new_scene=False, memory='selected', memories=[dict(box='imp0', frame=0)]),
            dict(id='nat2', track='v2', start=162, frames=51, exact=True, prompt='Continue v2', seed=2),
        ], requires=['imported-videos-1', 'timeline-tracks-1'], tracks=[
            dict(id='v1', type='video', name='One'), dict(id='v2', type='video', name='Two'),
        ])
        inf_xt = protection.source_info(doc_xt, 2, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual((inf_xt['status'], inf_xt['mode'], inf_xt['same_shot'], inf_xt['source']['timeline']['box']),
                         ('ready', 'continuation', True, 'cut1'))

    def test_load_anchors_short_trimmed_span_suppresses_capstone_and_bounds_by_video_tokens(self):
        # 27 tokens (0..26) with distinct per-token values so slot indices are unambiguous.
        v_tok = torch.arange(27, dtype=torch.float32).view(1, 1, 27, 1, 1).expand(1, 24, 27, 4, 4).clone()
        e_ctx = dict(index=1, stem='seg_0001', created='ctx1', frames=90, context_frames=39, played=51,
                     latent_width=64, latent_height=64, timeline=dict(box='a', layout='l1'))
        store.save_segment(self.folder, e_ctx, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_ctx, 2: entry(2, 'b')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))

        # Untrimmed with src_ctx=39 uses front_slot = 5 * ceil(39/17) = 15 (continuous with trim).
        doc_u = parsed([
            dict(id='a', frames=51, prompt='Root with ctx', seed=1),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ])
        front_u, back_u, _ = protection.load_anchors(self.segment(self.info(doc_u, 1, entries)))
        self.assertTrue(torch.equal(front_u, v_tok[:, :, 15:16]))
        self.assertTrue(torch.equal(back_u, v_tok[:, :, 25:26]))

        # Trimming 1 frame off tail (trim_out=50) keeps the exact same front_slot=15 (no discontinuous jump).
        doc_t50 = parsed([
            dict(id='a', frames=51, prompt='Root with ctx', seed=1, trim_in=0, trim_out=50),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        front_50, back_50, _ = protection.load_anchors(self.segment(self.info(doc_t50, 1, entries)))
        self.assertTrue(torch.equal(front_50, v_tok[:, :, 15:16]))
        self.assertTrue(torch.equal(back_50, v_tok[:, :, 25:26]))

        # Short trimmed span [39, 49) has no 17k grid slot: suppresses back and picks in-span front (slot 12).
        doc_short_ctx = parsed([
            dict(id='a', frames=51, prompt='Root with ctx', seed=1, trim_in=0, trim_out=10),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        front_sc, back_sc, desc_sc = protection.load_anchors(self.segment(self.info(doc_short_ctx, 1, entries)))
        self.assertIsNone(back_sc)
        self.assertTrue(desc_sc['capstone_suppressed'])
        self.assertTrue(torch.equal(front_sc, v_tok[:, :, 12:13]))

        # Short trimmed span [2, 16) with src_ctx=0 has no 17k grid slot: suppresses back and picks in-span front (slot 2).
        e_fresh = dict(index=1, stem='seg_0001', created='fresh1', frames=90, context_frames=0, played=90,
                       latent_width=64, latent_height=64, timeline=dict(box='a', layout='l1'))
        store.save_segment(self.folder, e_fresh, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries_fresh = {1: e_fresh, 2: entry(2, 'b')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries_fresh.values())))
        doc_short = parsed([
            dict(id='a', frames=90, prompt='Fresh root', seed=1, trim_in=2, trim_out=16),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        front_s, back_s, desc_s = protection.load_anchors(self.segment(self.info(doc_short, 1, entries_fresh)))
        self.assertIsNone(back_s)
        self.assertTrue(desc_s['capstone_suppressed'])
        self.assertTrue(torch.equal(front_s, v_tok[:, :, 2:3]))

        # Stale metadata frames=209 larger than actual 27 video_tokens on disk is safely bounded to slot 25.
        e_over = dict(index=1, stem='seg_0001', created='over1', frames=209, context_frames=0, played=209,
                      latent_width=64, latent_height=64, timeline=dict(box='a', layout='l1'))
        store.save_segment(self.folder, e_over, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries_over = {1: e_over, 2: entry(2, 'b')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries_over.values())))
        doc_over = parsed([
            dict(id='a', frames=209, prompt='Fresh root', seed=1, trim_in=0, trim_out=190),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        info_over = self.info(doc_over, 1, entries_over)
        _, back_over, _ = protection.load_anchors(self.segment(info_over))
        self.assertTrue(torch.equal(back_over, v_tok[:, :, 25:26]))

    def test_current_source_uses_validated_source_dir_and_handles_created_timestamp_collisions(self):
        import datetime
        t_same = '2026-11-30T03:00:00'
        t_active = '2026-11-30T03:05:00'
        v_first = torch.full((1, 24, 27, 4, 4), 2.0, dtype=torch.float32)
        v_second = torch.full((1, 24, 27, 4, 4), 7.0, dtype=torch.float32)
        v_active = torch.full((1, 24, 27, 4, 4), 9.0, dtype=torch.float32)

        # Archive two distinct takes with the EXACT same 1-second `created` timestamp.
        e_first = dict(index=1, stem='seg_0001', created=t_same, frames=90, context_frames=0,
                       latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_first'))
        store.save_segment(self.folder, e_first, v_first, torch.zeros(1, 32, 2, 150), None)
        now = datetime.datetime(2026, 11, 30, 3, 0, 0)
        rel_first = store.move_take(self.folder, 'seg_0001', now)

        e_second = dict(index=1, stem='seg_0001', created=t_same, frames=90, context_frames=0,
                        latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_second'))
        store.save_segment(self.folder, e_second, v_second, torch.zeros(1, 32, 2, 150), None)
        rel_second = store.move_take(self.folder, 'seg_0001', now)

        e_active = dict(index=1, stem='seg_0001', created=t_active, frames=90, context_frames=0,
                        latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_active'))
        store.save_segment(self.folder, e_active, v_active, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_active, 2: entry(2, 'b')}
        store.write_manifest(self.folder, dict(
            version=1, name='test', segments=list(entries.values()),
            takes=[
                dict(index=1, archived=now.isoformat(timespec='seconds'), folder=rel_first),
                dict(index=1, archived=now.isoformat(timespec='seconds'), folder=rel_second),
            ],
        ))

        # Segment targeting e_first with source_dir resolves directly to rel_first despite rel_second sorting newer.
        info_first = dict(
            status='ready', mode='continuation', same_shot=True, source=dict(e_first),
            context_noise=False, capstone_suppressed='',
            source_dir=str(Path(self.folder) / rel_first),
        )
        front_1, _, _ = protection.load_anchors(self.segment(info_first))
        self.assertTrue(torch.equal(front_1, v_first[:, :, :1]))

        # Even without source_dir, _current_source matches _identity across all takes sharing `created`.
        info_no_hint = dict(info_first)
        info_no_hint.pop('source_dir')
        front_2, _, _ = protection.load_anchors(self.segment(info_no_hint))
        self.assertTrue(torch.equal(front_2, v_first[:, :, :1]))

        # A forged source_dir outside <folder>/takes is rejected (never reads external directory).
        with tempfile.TemporaryDirectory() as external_dir:
            e_ext = dict(index=1, stem='seg_0001', created='ext_only', frames=90, context_frames=0,
                         latent_width=64, latent_height=64, timeline=dict(box='a', layout='layout_ext'))
            store.save_segment(external_dir, e_ext, v_first, torch.zeros(1, 32, 2, 150), None)
            info_ext = dict(
                status='ready', mode='continuation', same_shot=True, source=dict(e_ext),
                context_noise=False, capstone_suppressed='', source_dir=external_dir,
            )
            with self.assertRaisesRegex(ValueError, 'source take changed'):
                protection.load_anchors(self.segment(info_ext))

    def test_visible_trim_guards_patch_origin_frame_and_source_info_reuses_manifest_and_take_index(self):
        import datetime
        from h3_continuity import stacks
        # Partial-clip patch entry with patch_origin_frame > 0 bypasses clip-local trim clamping.
        patch_src = dict(index=1, stem='seg_0001', created='p1', frames=56, context_frames=0,
                         patch_origin_frame=17, latent_width=64, latent_height=64, timeline=dict(box='a'))
        seg = self.segment(dict(status='ready', source=patch_src, trim_in=10, trim_end=40, base_frames=90))
        self.assertEqual(protection._visible_trim(seg, patch_src), (False, False, 0, 56, 0, 56))

        # source_info reuses passed manifest and TakeIndex without calling store.load_manifest.
        t1 = '2026-11-30T04:00:00'
        e1_old = dict(index=1, stem='seg_0001', created=t1, frames=90, context_frames=0,
                      latent_width=64, latent_height=64, timeline=dict(box='a', layout='l_old'))
        store.save_segment(self.folder, e1_old, self.video, torch.zeros(1, 32, 2, 150), None)
        now = datetime.datetime(2026, 11, 30, 4, 1, 0)
        rel = store.move_take(self.folder, 'seg_0001', now)
        e1_new = entry(1, 'a')
        store.save_segment(self.folder, e1_new, self.video, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e1_new, 2: entry(2, 'b')}
        manifest = dict(version=1, name='test', segments=list(entries.values()),
                        takes=[dict(index=1, archived=now.isoformat(timespec='seconds'), folder=rel)])
        store.write_manifest(self.folder, manifest)
        doc = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, source_take=t1),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        take_index = stacks.TakeIndex(self.folder)
        with mock.patch.object(store, 'load_manifest', side_effect=AssertionError('should reuse manifest')):
            info = protection.source_info(
                doc, 1, entries, lambda i, e: False, (), 0,
                folder=self.folder, manifest=manifest, take_index=take_index,
            )
        self.assertEqual(info['status'], 'ready')
        self.assertEqual(info['source']['created'], t1)

    def test_freeze_frame_root_anchors_to_frozen_token_and_ignores_hold_length(self):
        # 90 frames = 27 tokens (0..26) with distinct per-token values to verify exact token selection.
        v_tok = torch.arange(27, dtype=torch.float32).view(1, 1, 27, 1, 1).expand(1, 24, 27, 4, 4).clone()
        e_base = dict(index=1, stem='seg_0001', created='take_native', frames=90, context_frames=0, played=90,
                      latent_width=64, latent_height=64, timeline=dict(box='src', layout='l1'))
        store.save_segment(self.folder, e_base, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_base}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=[e_base]))

        # Frame 20 falls inside token 6 (frames [18, 22)); hold duration 48 must NOT slice 48 frames.
        doc = parsed([
            dict(id='frz', frames=48, exact=True, cut=True, new_scene=True, prompt='Frozen hold', seed=1,
                 freeze=dict(source_take='take_native', source_frame=20, frames=48)),
            dict(id='cont', frames=85, prompt='Continue from freeze', seed=2),
            dict(id='cut', frames=90, prompt='Same-scene cut after freeze', seed=3, cut=True, memory='scene'),
        ], requires=['clip-edits-1'])

        for idx, expected_mode, expected_same_shot in ((1, 'continuation', True), (2, 'cut_memory', False)):
            info = protection.source_info(doc, idx, entries, lambda i, e: False, (), 0, folder=self.folder)
            self.assertEqual(info['status'], 'ready')
            self.assertEqual(info['mode'], expected_mode)
            self.assertEqual(info['same_shot'], expected_same_shot)
            self.assertEqual(info['freeze_source_frame'], 20)
            self.assertNotIn('trim_in', info)
            self.assertNotIn('trim_end', info)
            self.assertTrue(info['capstone_suppressed'])
            with mock.patch.object(store, 'load_video_window', wraps=store.load_video_window) as load:
                front, back, desc = protection.load_anchors(self.segment(info))
            self.assertEqual(load.call_count, 1)
            self.assertTrue(torch.equal(front, v_tok[:, :, 6:7]))
            self.assertIsNone(back)
            self.assertEqual(desc['freeze_source_frame'], 20)
            self.assertNotIn('trim_in', desc)
            self.assertNotIn('trim_end', desc)
            self.assertTrue(desc['capstone_suppressed'])

            anc, off = protection.load_anchor_clip(self.segment(info), desc)
            self.assertEqual(off, 6)
            self.assertEqual(anc.shape[2], 1)
            self.assertTrue(torch.equal(anc, v_tok[:, :, 6:7]))
            self.assertTrue(torch.equal(anc, front))

        # Changing freeze["frames"] keeps token and source_digest identical.
        doc_longer_hold = parsed([
            dict(id='frz', frames=120, exact=True, cut=True, new_scene=True, prompt='Frozen hold', seed=1,
                 freeze=dict(source_take='take_native', source_frame=20, frames=120)),
            dict(id='cont', frames=85, prompt='Continue from freeze', seed=2),
        ], requires=['clip-edits-1'])
        _, _, desc_a = protection.load_anchors(self.segment(
            protection.source_info(doc, 1, entries, lambda i, e: False, (), 0, folder=self.folder)
        ))
        front_b, back_b, desc_b = protection.load_anchors(self.segment(
            protection.source_info(doc_longer_hold, 1, entries, lambda i, e: False, (), 0, folder=self.folder)
        ))
        self.assertTrue(torch.equal(front_b, v_tok[:, :, 6:7]))
        self.assertIsNone(back_b)
        self.assertEqual(desc_b['source_digest'], desc_a['source_digest'])

        # Changing freeze["source_frame"] within the SAME 4-frame token (20 -> 21, both token 6)
        # MUST still invalidate source_digest, and moving to another token (20 -> 22, token 7) updates both.
        doc_same_tok_frame = parsed([
            dict(id='frz', frames=48, exact=True, cut=True, new_scene=True, prompt='Frozen hold', seed=1,
                 freeze=dict(source_take='take_native', source_frame=21, frames=48)),
            dict(id='cont', frames=85, prompt='Continue from freeze', seed=2),
        ], requires=['clip-edits-1'])
        front_c, _, desc_c = protection.load_anchors(self.segment(
            protection.source_info(doc_same_tok_frame, 1, entries, lambda i, e: False, (), 0, folder=self.folder)
        ))
        self.assertTrue(torch.equal(front_c, v_tok[:, :, 6:7]))
        self.assertEqual(desc_c['freeze_source_frame'], 21)
        self.assertNotEqual(desc_c['source_digest'], desc_a['source_digest'])

        doc_next_tok_frame = parsed([
            dict(id='frz', frames=48, exact=True, cut=True, new_scene=True, prompt='Frozen hold', seed=1,
                 freeze=dict(source_take='take_native', source_frame=22, frames=48)),
            dict(id='cont', frames=85, prompt='Continue from freeze', seed=2),
        ], requires=['clip-edits-1'])
        front_d, _, desc_d = protection.load_anchors(self.segment(
            protection.source_info(doc_next_tok_frame, 1, entries, lambda i, e: False, (), 0, folder=self.folder)
        ))
        self.assertTrue(torch.equal(front_d, v_tok[:, :, 7:8]))
        self.assertEqual(desc_d['freeze_source_frame'], 22)
        self.assertNotEqual(desc_d['source_digest'], desc_a['source_digest'])

    def test_freeze_frame_root_accounts_for_context_frames_patch_origin_and_clamping(self):
        # Partial-clip patch with context_frames=22, patch_origin_frame=17, played=34, total=56 frames (17 tokens).
        v_patch = torch.arange(17, dtype=torch.float32).view(1, 1, 17, 1, 1).expand(1, 24, 17, 4, 4).clone()
        e_patch = dict(index=1, stem='patch@p1', created='take_patch', frames=56, context_frames=22, played=34,
                       patch_origin_frame=17, latent_width=64, latent_height=64, timeline=dict(box='src', layout='lp'))
        store.save_segment(self.folder, e_patch, v_patch, torch.zeros(1, 32, 2, 93), None)
        manifest = dict(version=1, name='test', segments=[], patches=[e_patch])
        store.write_manifest(self.folder, manifest)

        # source_frame=20 -> local_frame = 20 - 17 = 3 -> abs_frame = 22 + 3 = 25 -> token 7 ([22, 26)).
        doc = parsed([
            dict(id='frz', frames=39, exact=True, cut=True, new_scene=True, prompt='Frozen patch', seed=1,
                 freeze=dict(source_take='take_patch', source_frame=20, frames=39)),
            dict(id='cont', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        info = protection.source_info(doc, 1, {}, lambda i, e: False, (), 0, folder=self.folder, manifest=manifest)
        self.assertEqual(info['status'], 'ready')
        front, back, _ = protection.load_anchors(self.segment(info))
        anc, off = protection.load_anchor_clip(self.segment(info))
        self.assertTrue(torch.equal(front, v_patch[:, :, 7:8]))
        self.assertIsNone(back)
        self.assertEqual(off, 7)
        self.assertTrue(torch.equal(anc, v_patch[:, :, 7:8]))

        # Out-of-range source_frame=999 clamps safely to the last valid token (token 16).
        doc_high = parsed([
            dict(id='frz', frames=39, exact=True, cut=True, new_scene=True, prompt='Frozen patch', seed=1,
                 freeze=dict(source_take='take_patch', source_frame=999, frames=39)),
            dict(id='cont', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        info_high = protection.source_info(doc_high, 1, {}, lambda i, e: False, (), 0, folder=self.folder, manifest=manifest)
        front_h, _, _ = protection.load_anchors(self.segment(info_high))
        anc_h, off_h = protection.load_anchor_clip(self.segment(info_high))
        self.assertEqual(off_h, 16)
        self.assertTrue(torch.equal(front_h, v_patch[:, :, 16:17]))
        self.assertTrue(torch.equal(anc_h, v_patch[:, :, 16:17]))

    def test_freeze_frame_root_spliced_full_clip_partial_patch_coordinates(self):
        # Grid-aligned partial AI patch spliced into a full 37-token (124-frame) base latent
        # (base_ctx=39, base_played=85, output_start_l=51): MP4-space metadata keeps context_frames=0,
        # patch_origin_frame=12, frames=56, played=56 while latent_is_full_clip=True.
        v_full = torch.arange(37, dtype=torch.float32).view(1, 1, 37, 1, 1).expand(1, 24, 37, 4, 4).clone()
        e_spliced = dict(
            index=1, stem='patch@p_splice', created='take_spliced', frames=56, context_frames=0, played=56,
            patch_origin_frame=12, latent_is_full_clip=True,
            patch_window=dict(is_full_clip=False, context_frames=39, output_start_l=51, total_l=124),
            latent_width=64, latent_height=64, timeline=dict(box='src', layout='ls'),
        )
        store.save_segment(self.folder, e_spliced, v_full, torch.zeros(1, 32, 2, 207), None)

        # Also cover legacy manifests storing patch_window only under timeline['patch_window'] without total_l.
        e_spliced_tl = dict(
            index=1, stem='patch@p_splice_tl', created='take_spliced_tl', frames=56, context_frames=0, played=56,
            patch_origin_frame=12, latent_is_full_clip=True,
            latent_width=64, latent_height=64,
            timeline=dict(box='src', layout='ls2', patch_window=dict(is_full_clip=False, context_frames=39, output_start_l=51)),
        )
        store.save_segment(self.folder, e_spliced_tl, v_full, torch.zeros(1, 32, 2, 207), None)

        manifest = dict(version=1, name='test', segments=[], patches=[e_spliced, e_spliced_tl])
        store.write_manifest(self.folder, manifest)

        # source_frame=30 -> abs_frame = 39 + 30 = 69 -> token 21 ([69, 73)).
        # source_frame=70 (past partial MP4 window 56) -> abs_frame = 39 + 70 = 109 -> token 32 ([107, 111)).
        # source_frame=999 -> clamped to played-1=84 -> abs_frame = 123 -> token 36 ([120, 124)).
        for take_id in ('take_spliced', 'take_spliced_tl'):
            for src_frame, expected_slot in ((30, 21), (70, 32), (999, 36)):
                doc = parsed([
                    dict(id='frz', frames=39, exact=True, cut=True, new_scene=True, prompt='Frozen spliced', seed=1,
                         freeze=dict(source_take=take_id, source_frame=src_frame, frames=39)),
                    dict(id='cont', frames=85, prompt='Continue', seed=2),
                ], requires=['clip-edits-1'])
                info = protection.source_info(doc, 1, {}, lambda i, e: False, (), 0, folder=self.folder, manifest=manifest)
                self.assertEqual(info['status'], 'ready')
                front, back, desc = protection.load_anchors(self.segment(info))
                anc, off = protection.load_anchor_clip(self.segment(info), desc)
                self.assertIsNone(back)
                self.assertEqual(off, expected_slot)
                self.assertTrue(torch.equal(front, v_full[:, :, expected_slot:expected_slot + 1]))
                self.assertTrue(torch.equal(anc, v_full[:, :, expected_slot:expected_slot + 1]))

    def test_freeze_frame_anchor_phase_stats_validation_and_same_token_receipt_invalidation(self):
        v_tok = torch.arange(27, dtype=torch.float32).view(1, 1, 27, 1, 1).expand(1, 24, 27, 4, 4).clone()
        e_base = dict(index=1, stem='seg_0001', created='take_native', frames=90, context_frames=0, played=90,
                      latent_width=64, latent_height=64, timeline=dict(box='src', layout='l1'))
        store.save_segment(self.folder, e_base, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_base}
        manifest = dict(version=1, name='test', segments=[e_base])
        store.write_manifest(self.folder, manifest)

        # 1-token freeze anchor works with compute_phase_stats for both phase-0 (slot 5) and phase-1 (slot 6).
        for src_frame, expected_slot in ((17, 5), (20, 6)):
            doc = parsed([
                dict(id='frz', frames=48, exact=True, cut=True, new_scene=True, prompt='Frozen hold', seed=1,
                     freeze=dict(source_take='take_native', source_frame=src_frame, frames=48)),
                dict(id='cont', frames=85, prompt='Continue', seed=2),
            ], requires=['clip-edits-1'])
            info = protection.source_info(doc, 1, entries, lambda i, e: False, (), 0, folder=self.folder, manifest=manifest)
            anc, off = protection.load_anchor_clip(self.segment(info))
            self.assertEqual((off, anc.shape[2]), (expected_slot, 1))
            stats = protection.compute_phase_stats(anc, abs_offset=off)
            expected_mean = torch.full((24,), float(expected_slot), dtype=torch.float32)
            self.assertTrue(torch.allclose(stats[0].mean, expected_mean))
            self.assertTrue(torch.allclose(stats[1].mean, expected_mean))
            self.assertTrue(torch.allclose(stats['all'].mean, expected_mean))

        # load_anchor_clip freeze branch rejects non-floating-point or wrong-temporal-length tensors.
        doc_20 = parsed([
            dict(id='frz', frames=48, exact=True, cut=True, new_scene=True, prompt='Frozen hold', seed=1,
                 freeze=dict(source_take='take_native', source_frame=20, frames=48)),
            dict(id='cont', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        doc_21 = parsed([
            dict(id='frz', frames=48, exact=True, cut=True, new_scene=True, prompt='Frozen hold', seed=1,
                 freeze=dict(source_take='take_native', source_frame=21, frames=48)),
            dict(id='cont', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        seg_20 = self.segment(protection.source_info(doc_20, 1, entries, lambda i, e: False, (), 0, folder=self.folder, manifest=manifest))
        seg_21 = self.segment(protection.source_info(doc_21, 1, entries, lambda i, e: False, (), 0, folder=self.folder, manifest=manifest))

        with mock.patch.object(store, 'load_video_window', return_value=torch.zeros(1, 24, 1, 4, 4, dtype=torch.int64)):
            with self.assertRaisesRegex(ValueError, 'compatible H3 video anchor'):
                protection.load_anchor_clip(seg_20)
        with mock.patch.object(store, 'load_video_window', return_value=torch.zeros(1, 24, 2, 4, 4, dtype=torch.float32)):
            with self.assertRaisesRegex(ValueError, 'compatible H3 video anchor'):
                protection.load_anchor_clip(seg_20)

        # Same-token freeze["source_frame"] change (20 -> 21, both slot 6) invalidates cached receipts.
        _, _, desc_20 = protection.load_anchors(seg_20)
        _, _, desc_21 = protection.load_anchors(seg_21)
        fp_20 = protection.cache_descriptor(seg_20)
        fp_21 = protection.cache_descriptor(seg_21)
        self.assertEqual((fp_20['anchor_offset'], fp_21['anchor_offset']), (6, 6))
        self.assertNotEqual(desc_20['source_digest'], desc_21['source_digest'])
        self.assertNotEqual(fp_20, fp_21)

        samples = torch.zeros(1, 24, 12, 4, 4)
        sample_digest = protection.disk_cache.content_digest(samples)

        def _make_receipt(desc, offset):
            r = protection.ProtectionReceipt()
            r.complete = True
            r.from_cache = True
            r.accepted.add(sample_digest)
            r.descriptor = dict(
                desc, protection_mode='full', strength=0.7, anchor_offset=offset,
                attention_balance=None, attention_blocks=None, seam_adapter_strength=0.0,
            )
            r.prepared = protection._json_canonical(dict(
                method=protection.METHOD, base_descriptor=desc, anchor_offset=offset,
                protection_mode='full', strength=0.7, configured_attention_balance=None,
                configured_attention_blocks=None, seam_adapter_strength=0.0,
                has_spatial_mask=False, windowed_at_prepare=False, cw_policy='auto',
            ))
            return r

        r_20 = _make_receipt(desc_20, fp_20['anchor_offset'])
        r_21 = _make_receipt(desc_21, fp_21['anchor_offset'])
        latent = dict(samples=samples)

        self.assertEqual(protection._validate_cached_receipt(seg_20, r_20, r_20, latent)['source_digest'],
                         desc_20['source_digest'])
        self.assertEqual(protection._validate_cached_receipt(seg_21, r_21, r_21, latent)['source_digest'],
                         desc_21['source_digest'])
        with self.assertRaisesRegex(ValueError, 'does not match'):
            protection._validate_cached_receipt(seg_21, r_21, r_20, latent)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            protection._validate_cached_receipt(seg_20, r_20, r_21, latent)

    def test_freeze_frame_root_resolves_archived_take_and_reports_missing_take_error(self):
        import datetime
        from h3_continuity import stacks
        t_arch = '2026-11-30T05:00:00'
        t_curr = '2026-11-30T05:05:00'
        v_arch = torch.arange(27, dtype=torch.float32).view(1, 1, 27, 1, 1).expand(1, 24, 27, 4, 4).clone()
        v_curr = torch.full((1, 24, 27, 4, 4), -5.0, dtype=torch.float32)

        e_arch = dict(index=1, stem='seg_0001', created=t_arch, frames=90, context_frames=0,
                      latent_width=64, latent_height=64, timeline=dict(box='src', layout='l_arch'))
        store.save_segment(self.folder, e_arch, v_arch, torch.zeros(1, 32, 2, 150), None)
        now = datetime.datetime(2026, 11, 30, 5, 5, 0)
        rel_arch = store.move_take(self.folder, 'seg_0001', now)

        e_curr = dict(index=1, stem='seg_0001', created=t_curr, frames=90, context_frames=0,
                      latent_width=64, latent_height=64, timeline=dict(box='src', layout='l_curr'))
        store.save_segment(self.folder, e_curr, v_curr, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_curr}
        manifest = dict(
            version=1, name='test', segments=[e_curr],
            takes=[dict(index=1, archived=now.isoformat(timespec='seconds'), folder=rel_arch)],
        )
        store.write_manifest(self.folder, manifest)

        doc = parsed([
            dict(id='frz', frames=39, exact=True, cut=True, new_scene=True, prompt='Frozen arch', seed=1,
                 freeze=dict(source_take=t_arch, source_frame=17, frames=39)),
            dict(id='cont', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        take_index = stacks.TakeIndex(self.folder)
        with mock.patch.object(store, 'load_manifest', side_effect=AssertionError('should reuse manifest')):
            info = protection.source_info(
                doc, 1, entries, lambda i, e: False, (), 0,
                folder=self.folder, manifest=manifest, take_index=take_index,
            )
        self.assertEqual(info['status'], 'ready')
        self.assertEqual(info['source']['created'], t_arch)
        self.assertEqual(info['freeze_source_frame'], 17)
        self.assertIn('source_dir', info)
        self.assertTrue(info['source_dir'].endswith(rel_arch))
        # Frame 17 is token 5 ([17, 18)).
        front, back, desc = protection.load_anchors(self.segment(info))
        self.assertTrue(torch.equal(front, v_arch[:, :, 5:6]))
        self.assertIsNone(back)
        self.assertEqual(desc['source_created'], t_arch)
        anc, off = protection.load_anchor_clip(self.segment(info), desc)
        self.assertEqual(off, 5)
        self.assertTrue(torch.equal(anc, v_arch[:, :, 5:6]))

        # Missing freeze source_take returns status='error' with clear render-required reason.
        doc_missing = parsed([
            dict(id='frz', frames=39, exact=True, cut=True, new_scene=True, prompt='Missing take', seed=1,
                 freeze=dict(source_take='2026-11-30T99:99:99', source_frame=17, frames=39)),
            dict(id='cont', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        err_info = protection.source_info(doc_missing, 1, entries, lambda i, e: True, (), 0, folder=self.folder)
        self.assertEqual(err_info['status'], 'error')
        self.assertIn('render', err_info['reason'].lower())

    def test_freeze_frame_root_backed_by_imported_or_latentless_take_falls_back_or_skips(self):
        imp_take = dict(index=1, stem='seg_0001', created='imp_take', frames=72, context_frames=0,
                        imported=True, has_latents=False, timeline=dict(box='imp0', imported=True))
        nat1 = dict(index=2, stem='seg_0002', created='nat1', frames=90, context_frames=39, played=51,
                    latent_width=64, latent_height=64, timeline=dict(box='nat1', layout='l1'))
        nat2 = dict(index=3, stem='seg_0003', created='nat2', frames=90, context_frames=39, played=51,
                    latent_width=64, latent_height=64, timeline=dict(box='nat2', layout='l2'))
        for e in (nat1, nat2):
            store.save_segment(self.folder, e, self.video, torch.zeros(1, 32, 2, 150), None)
        entries = {1: imp_take, 2: nat1, 3: nat2}
        manifest = dict(version=1, name='test', segments=list(entries.values()))
        store.write_manifest(self.folder, manifest)

        doc = parsed([
            dict(id='frz_imp', frames=48, exact=True, cut=True, new_scene=True, prompt='Frozen import', seed=1,
                 freeze=dict(source_take='imp_take', source_frame=10, frames=48)),
            dict(id='nat1', frames=51, prompt='Continue 1', seed=2),
            dict(id='nat2', frames=51, prompt='Continue 2', seed=3),
            dict(id='cut3', frames=90, prompt='Same-scene cut', seed=4, cut=True, memory='scene'),
        ], requires=['clip-edits-1'])

        # First native clip after imported freeze root skips cleanly (no ValueError).
        inf1 = protection.source_info(doc, 1, entries, lambda i, e: True, (), 0, folder=self.folder, manifest=manifest)
        self.assertEqual(inf1['status'], 'skip')

        # Subsequent continuation and same-scene cut fall back to earliest rendered native clip `nat1`
        # (and do NOT inherit freeze_source_frame from the skipped imported freeze root).
        inf2 = protection.source_info(doc, 2, entries, lambda i, e: True, (), 0, folder=self.folder, manifest=manifest)
        self.assertEqual((inf2['status'], inf2['mode'], inf2['same_shot'], inf2['source']['timeline']['box']),
                         ('ready', 'continuation', True, 'nat1'))
        self.assertNotIn('freeze_source_frame', inf2)

        inf3 = protection.source_info(doc, 3, entries, lambda i, e: True, (), 0, folder=self.folder, manifest=manifest)
        self.assertEqual((inf3['status'], inf3['mode'], inf3['same_shot'], inf3['source']['timeline']['box']),
                         ('ready', 'cut_memory', False, 'nat1'))
        self.assertNotIn('freeze_source_frame', inf3)

    def test_reversed_full_root_swaps_anchors_and_respects_freeze_precedence(self):
        v_tok = torch.arange(27, dtype=torch.float32).view(1, 1, 27, 1, 1).expand(1, 24, 27, 4, 4).clone()
        e_root = entry(1, 'a')
        store.save_segment(self.folder, e_root, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_root, 2: entry(2, 'b'), 3: entry(3, 'c')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))

        doc_fwd = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Cut', seed=3, cut=True, memory='scene'),
        ])
        doc_rev = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, reverse=True),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Cut', seed=3, cut=True, memory='scene'),
        ], requires=['clip-edits-1'])
        doc_frozen_rev = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, reverse=True,
                 freeze=dict(source_take='take1', source_frame=10, frames=24)),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])

        info_fwd = self.info(doc_fwd, 1, entries)
        self.assertIs(info_fwd['reverse'], False)
        front_f, back_f, desc_f = protection.load_anchors(self.segment(info_fwd))
        self.assertTrue(torch.equal(front_f, v_tok[:, :, 0:1]))
        self.assertTrue(torch.equal(back_f, v_tok[:, :, 25:26]))
        self.assertNotIn('reverse', desc_f)

        # Legacy protection_source without 'reverse' key produces identical descriptor & digest.
        legacy_info = dict(info_fwd)
        legacy_info.pop('reverse')
        _, _, desc_legacy = protection.load_anchors(self.segment(legacy_info))
        self.assertEqual(desc_legacy, desc_f)

        # Reversed full root swaps front (slot 25) and back (slot 0) and records reverse=True.
        info_rev = self.info(doc_rev, 1, entries)
        self.assertIs(info_rev['reverse'], True)
        front_r, back_r, desc_r = protection.load_anchors(self.segment(info_rev))
        self.assertTrue(torch.equal(front_r, v_tok[:, :, 25:26]))
        self.assertTrue(torch.equal(back_r, v_tok[:, :, 0:1]))
        self.assertIs(desc_r.get('reverse'), True)
        self.assertNotEqual(desc_r['source_digest'], desc_f['source_digest'])

        # Cut memory (capstone suppressed) on reversed root still uses slot 25 as front and None as back.
        info_rev_cut = self.info(doc_rev, 2, entries)
        self.assertIs(info_rev_cut['reverse'], True)
        front_rc, back_rc, desc_rc = protection.load_anchors(self.segment(info_rev_cut))
        self.assertTrue(torch.equal(front_rc, v_tok[:, :, 25:26]))
        self.assertIsNone(back_rc)
        self.assertIs(desc_rc.get('reverse'), True)

        # Frozen clip with reverse=True still reports reverse=False via stacks._box_reverse.
        info_frz = self.info(doc_frozen_rev, 1, entries)
        self.assertIs(info_frz['reverse'], False)

    def test_reversed_trimmed_root_swaps_anchors_and_handles_short_spans_without_capstone(self):
        v_tok = torch.arange(27, dtype=torch.float32).view(1, 1, 27, 1, 1).expand(1, 24, 27, 4, 4).clone()
        e_fresh = dict(index=1, stem='seg_0001', created='fresh1', frames=90, context_frames=0, played=90,
                       latent_width=64, latent_height=64, timeline=dict(box='a', layout='l1'))
        store.save_segment(self.folder, e_fresh, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_fresh, 2: entry(2, 'b')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))

        # Trimmed [10, 70) with reverse=True swaps slot 5 (frame 17) and slot 20 (frame 68).
        doc_trim_rev = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, trim_in=10, trim_out=70, reverse=True),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        info_tr = self.info(doc_trim_rev, 1, entries)
        self.assertIs(info_tr['reverse'], True)
        front_tr, back_tr, desc_tr = protection.load_anchors(self.segment(info_tr))
        self.assertTrue(torch.equal(front_tr, v_tok[:, :, 20:21]))
        self.assertTrue(torch.equal(back_tr, v_tok[:, :, 5:6]))
        self.assertIs(desc_tr.get('reverse'), True)
        self.assertEqual((desc_tr['trim_in'], desc_tr['trim_end']), (10, 70))

        # Same-shot fallback on trimmed reversed root [10, 70) -> visible span [5, 21), exit seam is [5, 17).
        anc_tr, off_tr = protection.load_anchor_clip(self.segment(info_tr), desc_tr)
        self.assertEqual(off_tr, 5)
        self.assertEqual(anc_tr.shape[2], protection.TAIL_ANCHOR_TOKENS)
        self.assertTrue(torch.equal(anc_tr, v_tok[:, :, 5:5 + protection.TAIL_ANCHOR_TOKENS]))

        # Short reversed span [2, 16) has no 17k capstone: suppresses back and picks last in-span token (slot 4).
        doc_short_rev = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, trim_in=2, trim_out=16, reverse=True),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        front_sr, back_sr, desc_sr = protection.load_anchors(self.segment(self.info(doc_short_rev, 1, entries)))
        self.assertIsNone(back_sr)
        self.assertTrue(desc_sr['capstone_suppressed'])
        self.assertIs(desc_sr.get('reverse'), True)
        self.assertTrue(torch.equal(front_sr, v_tok[:, :, 4:5]))

        # Ultra-narrow reversed span [2, 4) inside single 4-frame token 1: falls back to overlapping token 1.
        doc_narrow_rev = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, trim_in=2, trim_out=4, reverse=True),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        front_nr, back_nr, desc_nr = protection.load_anchors(self.segment(self.info(doc_narrow_rev, 1, entries)))
        self.assertIsNone(back_nr)
        self.assertTrue(desc_nr['capstone_suppressed'])
        self.assertTrue(torch.equal(front_nr, v_tok[:, :, 1:2]))

        # Short reversed span [39, 49) with src_ctx=39: tokens starting in [39, 49) are 12, 13, 14 -> picks slot 14.
        e_ctx = dict(index=1, stem='seg_0001', created='ctx1', frames=90, context_frames=39, played=51,
                     latent_width=64, latent_height=64, timeline=dict(box='a', layout='l1'))
        store.save_segment(self.folder, e_ctx, v_tok, torch.zeros(1, 32, 2, 150), None)
        entries_ctx = {1: e_ctx, 2: entry(2, 'b')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries_ctx.values())))
        doc_ctx_rev = parsed([
            dict(id='a', frames=51, prompt='Root with ctx', seed=1, trim_in=0, trim_out=10, reverse=True),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        front_cr, back_cr, desc_cr = protection.load_anchors(self.segment(self.info(doc_ctx_rev, 1, entries_ctx)))
        self.assertIsNone(back_cr)
        self.assertTrue(desc_cr['capstone_suppressed'])
        self.assertTrue(torch.equal(front_cr, v_tok[:, :, 14:15]))

    def test_reverse_toggle_invalidates_digest_fingerprint_and_cached_receipt(self):
        # Use a constant tensor so front == back; toggling reverse MUST still change source_digest.
        v_const = torch.full((1, 24, 27, 4, 4), 1.25, dtype=torch.float32)
        e_root = entry(1, 'a')
        store.save_segment(self.folder, e_root, v_const, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_root, 2: entry(2, 'b')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))

        doc_fwd = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, reverse=False),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])
        doc_rev = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, reverse=True),
            dict(id='b', frames=85, prompt='Continue', seed=2),
        ], requires=['clip-edits-1'])

        seg_fwd = self.segment(self.info(doc_fwd, 1, entries))
        seg_rev = self.segment(self.info(doc_rev, 1, entries))

        _, _, desc_fwd = protection.load_anchors(seg_fwd)
        _, _, desc_rev = protection.load_anchors(seg_rev)
        self.assertNotEqual(desc_fwd['source_digest'], desc_rev['source_digest'])

        fp_fwd = protection.cache_descriptor(seg_fwd)
        fp_rev = protection.cache_descriptor(seg_rev)
        self.assertNotEqual(fp_fwd, fp_rev)
        self.assertEqual(fp_fwd['anchor_offset'], 27 - protection.TAIL_ANCHOR_TOKENS)
        self.assertEqual(fp_rev['anchor_offset'], 0)

        # Build matching receipts for fwd and rev and verify _validate_cached_receipt rejects cross-direction reuse.
        samples = torch.zeros(1, 24, 12, 4, 4)
        sample_digest = protection.disk_cache.content_digest(samples)

        def _make_receipt(desc, offset):
            r = protection.ProtectionReceipt()
            r.complete = True
            r.from_cache = True
            r.accepted.add(sample_digest)
            r.descriptor = dict(
                desc, protection_mode='full', strength=0.7, anchor_offset=offset,
                attention_balance=None, attention_blocks=None, seam_adapter_strength=0.0,
            )
            r.prepared = protection._json_canonical(dict(
                method=protection.METHOD, base_descriptor=desc, anchor_offset=offset,
                protection_mode='full', strength=0.7, configured_attention_balance=None,
                configured_attention_blocks=None, seam_adapter_strength=0.0,
                has_spatial_mask=False, windowed_at_prepare=False, cw_policy='auto',
            ))
            return r

        r_fwd = _make_receipt(desc_fwd, fp_fwd['anchor_offset'])
        r_rev = _make_receipt(desc_rev, fp_rev['anchor_offset'])
        latent = dict(samples=samples)

        # Matching direction validates cleanly.
        self.assertEqual(protection._validate_cached_receipt(seg_fwd, r_fwd, r_fwd, latent)['source_digest'],
                         desc_fwd['source_digest'])
        self.assertEqual(protection._validate_cached_receipt(seg_rev, r_rev, r_rev, latent)['source_digest'],
                         desc_rev['source_digest'])

        # Opposite direction is rejected in both False->True and True->False transitions.
        with self.assertRaisesRegex(ValueError, 'does not match'):
            protection._validate_cached_receipt(seg_rev, r_rev, r_fwd, latent)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            protection._validate_cached_receipt(seg_fwd, r_fwd, r_rev, latent)

    def test_reversed_same_shot_seam_fallback_tiebreak_and_phase_stats(self):
        # Construct root with distinct spatial patterns at start [0:12) and end [15:27) and distinct phase-0/phase-1 stats.
        root_video = torch.zeros(1, 24, 27, 4, 4, dtype=torch.float32)
        for t in range(27):
            root_video[:, :, t] = 2.0 if (t % 5 == 0) else -1.0
        # Add spatially varying pattern (identical at start and end for tie-break test, distinct in middle).
        pattern_edge = torch.linspace(-1.0, 1.0, 16, dtype=torch.float32).view(1, 1, 1, 4, 4)
        pattern_mid = torch.linspace(1.0, -1.0, 16, dtype=torch.float32).view(1, 1, 1, 4, 4)
        root_video[:, 0:3, :12] += pattern_edge
        root_video[:, 0:3, 12:15] += pattern_mid
        root_video[:, 0:3, 15:] += pattern_edge

        e_root = entry(1, 'a')
        store.save_segment(self.folder, e_root, root_video, torch.zeros(1, 32, 2, 150), None)
        entries = {1: e_root, 2: entry(2, 'b'), 3: entry(3, 'c')}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=list(entries.values())))

        doc_rev = parsed([
            dict(id='a', frames=90, prompt='Room', seed=1, reverse=True),
            dict(id='b', frames=85, prompt='Continue', seed=2),
            dict(id='c', frames=90, prompt='Cut', seed=3, cut=True, memory='scene'),
        ], requires=['clip-edits-1'])

        info_cont = self.info(doc_rev, 1, entries)
        # Flat carried_video -> falls back to anc_start (0) with TAIL_ANCHOR_TOKENS in native forward order.
        seg_flat = self.segment(info_cont)
        anc_flat, off_flat = protection.load_anchor_clip(seg_flat)
        self.assertEqual(off_flat, 0)
        self.assertEqual(anc_flat.shape[2], protection.TAIL_ANCHOR_TOKENS)
        self.assertTrue(torch.equal(anc_flat, root_video[:, :, :protection.TAIL_ANCHOR_TOKENS]))

        # Tie-break test: carried seam matches both [0:12) and [15:27) equally -> prefer_start=True picks rel == 0.
        carried_tie = root_video[:, :, :12].clone()
        seg_tie = nodes.SegmentPlan(seg_flat.sequence, 39, 0, 124, (4, 4), carried_tie, None,
                                    protection_source=info_cont)
        anc_tie, off_tie = protection.load_anchor_clip(seg_tie)
        self.assertEqual(off_tie, 0)
        self.assertTrue(torch.equal(anc_tie, root_video[:, :, :protection.TAIL_ANCHOR_TOKENS]))
        self.assertEqual(
            protection._select_framing_window(root_video, carried_tie, protection.TAIL_ANCHOR_TOKENS, prefer_start=True),
            0,
        )
        self.assertEqual(
            protection._select_framing_window(root_video, carried_tie, protection.TAIL_ANCHOR_TOKENS, prefer_start=False),
            27 - protection.TAIL_ANCHOR_TOKENS,
        )

        # Cut memory (same_shot=False) loads full visible forward span with offset 0.
        info_cut = self.info(doc_rev, 2, entries)
        anc_cut, off_cut = protection.load_anchor_clip(self.segment(info_cut))
        self.assertEqual(off_cut, 0)
        self.assertTrue(torch.equal(anc_cut, root_video))

        # Native forward window preserves exact H3 5-token phase-0 / phase-1 stats.
        stats = protection.compute_phase_stats(anc_flat, abs_offset=off_flat)
        expected = protection.compute_phase_stats(root_video[:, :, :protection.TAIL_ANCHOR_TOKENS], abs_offset=0)
        self.assertTrue(torch.allclose(stats[0].mean, expected[0].mean))
        self.assertTrue(torch.allclose(stats[1].mean, expected[1].mean))
        self.assertGreater(float(stats[0].mean.mean()), float(stats[1].mean.mean()))


if __name__ == '__main__':
    unittest.main()
