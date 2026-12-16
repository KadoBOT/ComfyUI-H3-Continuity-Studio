"""Comprehensive backend unit & integration tests for seamless looped videos (`loop_to_start`, last clip only)."""

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import av
import numpy as np
import torch
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.continuity_support import enable_comfy_cpu  # noqa: E402

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    audio_tracks,
    flatten,
    imported_videos,
    media,
    nodes,
    protection,
    regeneration,
    still_prompt_preparation,
    stills,
    store,
    timeline as rules,
    timeline_node,
    timeline_prepare,
    timing,
    track_output,
    tracks,
)
from h3_continuity.timeline_api import artifacts as api_artifacts, contracts as api_contracts, planning as api_planning  # noqa: E402


def _doc(boxes, **extra):
    return {"version": 1, "prompt": extra.pop("prompt", ""), "boxes": boxes, **extra}


def _guide_file(name):
    return {"type": "output", "subfolder": "h3_previews", "filename": name}


def _solid_frames(count, rgb, size=(32, 48)):
    h, w = size
    out = torch.zeros((count, h, w, 3), dtype=torch.float32)
    out[..., 0] = rgb[0]
    out[..., 1] = rgb[1]
    out[..., 2] = rgb[2]
    return out


def _ramp_frames(count, start_rgb, end_rgb, size=(32, 48)):
    h, w = size
    out = torch.zeros((count, h, w, 3), dtype=torch.float32)
    for i in range(count):
        t = i / max(1, count - 1)
        for c in range(3):
            out[i, ..., c] = start_rgb[c] * (1.0 - t) + end_rgb[c] * t
    return out


def _write_fake_segment(
    folder,
    index,
    box_id,
    *,
    frames=22,
    context_frames=0,
    fps=24,
    rgb=(0.2, 0.5, 0.8),
    end_rgb=None,
    sample_rate=8000,
    waveform=None,
    layout=None,
    settings=None,
    loop_source=None,
    created=None,
    save_first=True,
    save_guide=False,
    save_mem=False,
    color_space="sRGB",
    codec="H.264",
    size=(32, 48),
):
    stem = store.stem(index)
    played = frames - context_frames
    out_count = round(played * fps / 24)
    images = _ramp_frames(out_count, rgb, end_rgb or rgb, size=size)
    if waveform is None and sample_rate:
        n_samples = timing.sample_at_frame(frames, sample_rate)
        t = torch.arange(n_samples, dtype=torch.float32) / sample_rate
        waveform = torch.stack([0.25 * torch.sin(2.0 * np.pi * 220.0 * t), 0.25 * torch.cos(2.0 * np.pi * 220.0 * t)], dim=0)
    seg_audio = None
    if waveform is not None and sample_rate:
        s0 = timing.sample_at_frame(context_frames, sample_rate)
        s1 = timing.sample_at_frame(frames, sample_rate)
        seg_audio = (waveform[:, s0:s1], sample_rate)
    mp4_name = stem + ".mp4"
    w, h = media.write_segment_video(
        os.path.join(folder, mp4_name), images, fps, 16, seg_audio, color_space=color_space, codec=codec
    )
    entry = {
        "index": index,
        "stem": stem,
        "frames": frames,
        "context_frames": context_frames,
        "carried_audio": bool(context_frames > 0 and waveform is not None),
        "latent_width": w,
        "latent_height": h,
        "audio_sample_rate": sample_rate,
        "created": created or f"2026-12-16T12:00:{index:02d}",
        "video": {
            "file": mp4_name,
            "fps": fps,
            "width": w,
            "height": h,
            "frames": out_count,
            "color_space": color_space,
            "codec": codec,
        },
        "timeline": {
            "box": box_id,
            "layout": layout or "dummy",
            "mode": "t2va",
            "settings": settings or {"width": w, "height": h, "context_frames": context_frames, "carry_audio": bool(context_frames), "ref_image_size": None},
            "seed": index,
        },
    }
    if loop_source is not None:
        entry["timeline"]["loop_source"] = loop_source
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    v_lat = torch.zeros((1, 24, tokens, max(1, h // 16), max(1, w // 16)), dtype=torch.float32)
    a_lat = torch.zeros((1, 32, 2, ticks), dtype=torch.float32)
    store.save_segment(folder, entry, v_lat, a_lat, waveform)
    store.save_last_frame(folder, entry, images[-1])
    if save_first:
        store.save_first_frame(folder, entry, images[0])
    if save_guide:
        store.save_first_guide_frame(folder, entry, _solid_frames(1, (0.9, 0.1, 0.2), size=size)[0])
    if save_mem:
        raw_24 = _solid_frames(frames, (0.1, 0.9, 0.3), size=size)
        store.save_memory_frames(folder, entry, raw_24)
    return entry


class LoopTimelineModelTests(unittest.TestCase):
    def test_parse_bool_validation_and_last_clip_only_semantics(self):
        # Invalid non-bool raises ValueError
        with self.assertRaises(ValueError):
            rules.parse(json.dumps(_doc([{"id": "a", "frames": 22, "prompt": "A.", "cut": True, "loop_to_start": "yes"}])))

        # Non-last stale loop_to_start=True does not crash parse(), is inactive, and does not alter layout_key.
        base = rules.parse(json.dumps(_doc([
            {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
            {"id": "b", "frames": 22, "prompt": "B.", "cut": True},
        ])))
        stale_non_last = rules.parse(json.dumps(_doc([
            {"id": "a", "frames": 22, "prompt": "A.", "cut": True, "loop_to_start": True},
            {"id": "b", "frames": 22, "prompt": "B.", "cut": True},
        ])))
        self.assertEqual(rules.first_clip_index(stale_non_last), 0)
        self.assertEqual(rules.last_clip_index(stale_non_last), 1)
        self.assertFalse(rules.is_loop_closing(stale_non_last, 0))
        self.assertFalse(rules.is_loop_closing(stale_non_last, 1))
        self.assertFalse(rules.is_loop_enabled(stale_non_last))
        self.assertFalse(rules.is_loop_trim_active(stale_non_last))
        self.assertEqual(rules.layout_key(base, 0), rules.layout_key(stale_non_last, 0))
        self.assertEqual(rules.layout_key(base, 1), rules.layout_key(stale_non_last, 1))

        # Enabling on last clip activates loop and changes ONLY last clip's layout_key.
        looped = rules.parse(json.dumps(_doc([
            {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
            {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True},
        ])))
        self.assertFalse(rules.is_loop_closing(looped, 0))
        self.assertTrue(rules.is_loop_closing(looped, 1))
        self.assertTrue(rules.is_loop_enabled(looped))
        self.assertTrue(rules.is_loop_trim_active(looped))
        self.assertEqual(rules.layout_key(base, 0), rules.layout_key(looped, 0))
        self.assertNotEqual(rules.layout_key(base, 1), rules.layout_key(looped, 1))

        # trim_out cutting off the closing frame disables loop trim while keeping loop enabled.
        trimmed = rules.parse(json.dumps(_doc(
            [
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True, "trim_out": 20},
            ],
            requires=[rules.CLIP_EDITS_FEATURE],
        )))
        self.assertTrue(rules.is_loop_enabled(trimmed))
        self.assertTrue(rules.is_loop_tail_trimmed(trimmed, 1))
        self.assertFalse(rules.is_loop_trim_active(trimmed))

    def test_tracks_mode_first_last_priority_and_render_order(self):
        # v2 has higher priority than v1 (overlays v1). Both start at 0: B (v2) owns frame 0, A (v1) ends last.
        doc = _doc(
            [
                {"id": "A", "track": "v1", "start": 0, "frames": 90, "exact": True, "cut": True, "prompt": "Base.", "loop_to_start": True},
                {"id": "B", "track": "v2", "start": 0, "frames": 22, "exact": True, "cut": True, "prompt": "Top."},
            ],
            tracks=[
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            requires=[tracks.FEATURE],
        )
        parsed = rules.parse(json.dumps(doc))
        self.assertEqual(rules.first_clip_index(parsed), 1)
        self.assertEqual(rules.last_clip_index(parsed), 0)
        self.assertTrue(rules.is_loop_closing(parsed, 0))
        self.assertTrue(rules.is_loop_trim_active(parsed))
        # render_order must place first_clip_index (B=1) BEFORE looped last_clip_index (A=0)
        order = rules.render_order(parsed)
        self.assertLess(order.index(1), order.index(0))

        # Leading gap (no clip at frame 0): picks earliest start, breaking ties by highest priority.
        doc_gap = _doc(
            [
                {"id": "A", "track": "v1", "start": 10, "frames": 30, "exact": True, "cut": True, "prompt": "A."},
                {"id": "B", "track": "v2", "start": 10, "frames": 20, "exact": True, "cut": True, "prompt": "B."},
                {"id": "C", "track": "v2", "start": 30, "frames": 30, "exact": True, "cut": True, "prompt": "C.", "loop_to_start": True},
            ],
            tracks=[
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            requires=[tracks.FEATURE],
        )
        parsed_gap = rules.parse(json.dumps(doc_gap))
        self.assertEqual(rules.first_clip_index(parsed_gap), 1)
        self.assertEqual(rules.last_clip_index(parsed_gap), 2)
        self.assertTrue(rules.is_loop_closing(parsed_gap, 2))

    def test_disallowed_last_clip_types_and_allowed_clip1_types(self):
        # Imported last clip -> disallowed
        imp_last = rules.parse(json.dumps(_doc(
            [
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "imported": True, "loop_to_start": True},
            ],
            requires=[rules.IMPORTED_VIDEOS_FEATURE],
        )))
        self.assertFalse(rules.is_loop_closing(imp_last, 1))
        self.assertIn("Imported", rules.loop_ineligible_reason(imp_last, 1))

        # Freeze last clip -> disallowed
        frz_last = rules.parse(json.dumps(_doc(
            [
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True,
                 "freeze": {"source_box": "a", "source_take": "t1", "source_frame": 0, "frames": 22}},
            ],
            requires=[rules.CLIP_EDITS_FEATURE],
        )))
        self.assertFalse(rules.is_loop_closing(frz_last, 1))
        self.assertIn("Freeze", rules.loop_ineligible_reason(frz_last, 1))

        # Stacked multi-layer last clip -> disallowed (and plan_box rejects)
        stk_last = rules.parse(json.dumps(_doc(
            [
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True,
                 "layers": [{"id": "b_alt", "prompt": "Alt."}],
                 "switch": {"cuts": [{"at": 5, "to": "b_alt"}], "fade": 0, "sound": "screen"}},
            ],
            requires=["video-layers-1"],
        )))
        self.assertFalse(rules.is_loop_closing(stk_last, 1))
        self.assertIn("stacked", rules.loop_ineligible_reason(stk_last, 1).lower())
        with self.assertRaises(ValueError):
            rules.plan_box(stk_last, 1, 39, False, 256, 256, "match", set(), set())

        # Imported Clip 1 + normal last clip -> ALLOWED!
        imp_first = rules.parse(json.dumps(_doc(
            [
                {"id": "a", "frames": 22, "prompt": "", "cut": True, "imported": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True},
            ],
            requires=[rules.IMPORTED_VIDEOS_FEATURE],
        )))
        self.assertTrue(rules.is_loop_closing(imp_first, 1))
        self.assertTrue(rules.is_loop_trim_active(imp_first))

    def test_single_clip_validation_and_non_destructive_last_preservation(self):
        # 1-clip missing First -> plan_box rejects
        no_first = rules.parse(json.dumps(_doc([
            {"id": "a", "frames": 22, "prompt": "Looping clouds.", "cut": True, "loop_to_start": True},
        ])))
        with self.assertRaisesRegex(ValueError, "First frame"):
            rules.plan_box(no_first, 0, 39, False, 256, 256, "match", set(), set())

        # 1-clip with exact=True, frames=1 -> plan_box rejects (< 2 frames)
        one_frame = rules.parse(json.dumps(_doc([
            {"id": "a", "frames": 1, "exact": True, "prompt": "Too short.", "cut": True, "first": "image1", "loop_to_start": True},
        ])))
        with self.assertRaisesRegex(ValueError, "at least 2 frames"):
            rules.plan_box(one_frame, 0, 39, False, 256, 256, "match", {"image1"}, set())

        # 1-clip with authored First slot and >= 2 frames -> valid!
        valid_single = rules.parse(json.dumps(_doc([
            {"id": "a", "frames": 22, "prompt": "Looping clouds.", "cut": True, "first": "image1", "last": "image2",
             "previews": [{"target": {"kind": "last"}, "frame": 21, "guide": _guide_file("saved_last.png")}],
             "loop_to_start": True},
        ])))
        self.assertEqual(valid_single.boxes[0].last, "image2")
        self.assertEqual(rules.accepted_endpoints(valid_single, 0, 39), {})
        self.assertEqual(rules.frame_guides(valid_single, 0, 39), [])
        slots = rules.box_slots(valid_single, 0, 39)
        self.assertEqual(slots.mode, "flf2va")
        self.assertEqual(slots.first, "image1")
        self.assertEqual(slots.last, "")
        plan = rules.plan_box(valid_single, 0, 39, False, 256, 256, "match", {"image1"}, set())
        self.assertTrue(any("preserved but ignored" in note for note in plan.notes))

        # Turn off loop_to_start -> saved box.last & last preview guide reactivate immediately!
        valid_single.boxes[0].loop_to_start = False
        self.assertEqual(rules.accepted_endpoints(valid_single, 0, 39), {"last": _guide_file("saved_last.png")})
        self.assertEqual(rules.frame_guides(valid_single, 0, 39), [(21, _guide_file("saved_last.png"))])
        valid_single.boxes[0].previews = []
        self.assertEqual(rules.box_slots(valid_single, 0, 39).last, "image2")

    def test_timeline_prepare_normalize_omits_false_and_strips_non_last(self):
        line = _doc([
            {"id": "a", "frames": 22, "prompt": "A.", "cut": True, "loop_to_start": True},
            {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": False},
        ])
        timeline_prepare.normalize(line)
        self.assertNotIn("loop_to_start", line["boxes"][0])
        self.assertNotIn("loop_to_start", line["boxes"][1])

        line2 = _doc([
            {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
            {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True},
        ])
        timeline_prepare.normalize(line2)
        self.assertNotIn("loop_to_start", line2["boxes"][0])
        self.assertTrue(line2["boxes"][1]["loop_to_start"])


class LoopFirstFrameStorageAndTrimTests(unittest.TestCase):
    def test_write_video_saves_first_and_last_and_archive_moves_them(self):
        with tempfile.TemporaryDirectory() as folder:
            images = _ramp_frames(22, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), size=(32, 48))
            entry = {"index": 1, "stem": "seg_0001", "frames": 22, "context_frames": 0, "timeline": {"box": "a"}}
            notes = []
            nodes._write_video(folder, entry, images, 24, 16, None, None, notes)
            first = store.load_first_frame(folder, entry)
            last = store.load_last_frame(folder, entry)
            self.assertIsNotNone(first)
            self.assertIsNotNone(last)
            self.assertGreater(float(first[..., 0].mean()), 0.9)
            self.assertGreater(float(last[..., 2].mean()), 0.9)

            store.save_first_guide_frame(folder, entry, _solid_frames(1, (0.0, 1.0, 0.0), size=(32, 48))[0])
            self.assertTrue(store.has_first_guide_frame(folder, entry))
            fg = store.load_first_guide_frame(folder, entry)
            self.assertGreater(float(fg[..., 1].mean()), 0.9)

            # Archiving and restoring via takes moves both _first.png and _first_guide.png
            import datetime
            manifest = {"version": 1, "name": "t", "segments": [entry], "takes": []}
            store.archive_box(folder, manifest, "a", datetime.datetime(2026, 12, 16, 12, 0, 0))
            self.assertFalse(os.path.exists(os.path.join(folder, "seg_0001_first.png")))
            self.assertFalse(os.path.exists(os.path.join(folder, "seg_0001_first_guide.png")))
            rel = manifest["takes"][0]["folder"]
            self.assertTrue(os.path.isfile(os.path.join(folder, rel, "seg_0001_first.png")))
            self.assertTrue(os.path.isfile(os.path.join(folder, rel, "seg_0001_first_guide.png")))
            store.put_back_take(folder, "seg_0001", rel, datetime.datetime(2026, 12, 16, 12, 0, 5))
            self.assertTrue(os.path.isfile(os.path.join(folder, "seg_0001_first.png")))
            self.assertTrue(os.path.isfile(os.path.join(folder, "seg_0001_first_guide.png")))

    def test_imported_video_ingest_saves_first_frame_png(self):
        with tempfile.TemporaryDirectory() as folder:
            # Fast-copy path (24 fps)
            src_24 = os.path.join(folder, "src24.mp4")
            media.write_segment_video(src_24, _ramp_frames(24, (0.9, 0.1, 0.1), (0.1, 0.1, 0.9), size=(32, 48)), 24, 16)
            seq_dir = os.path.join(folder, "seq")
            res = imported_videos.ingest_video(seq_dir, src_24, "box1", "src24.mp4")
            entry = res["entry"]
            first = store.load_first_frame(seq_dir, entry)
            last = store.load_last_frame(seq_dir, entry)
            self.assertIsNotNone(first)
            self.assertIsNotNone(last)
            self.assertGreater(float(first[..., 0].mean()), 0.7)
            self.assertGreater(float(last[..., 2].mean()), 0.7)

            # Normalized path (30 fps -> CFR 24 fps)
            src_30 = os.path.join(folder, "src30.mp4")
            media.write_segment_video(src_30, _ramp_frames(30, (0.1, 0.9, 0.1), (0.9, 0.1, 0.9), size=(32, 48)), 30, 16)
            res2 = imported_videos.ingest_video(seq_dir, src_30, "box2", "src30.mp4")
            entry2 = res2["entry"]
            first2 = store.load_first_frame(seq_dir, entry2)
            self.assertIsNotNone(first2)
            self.assertGreater(float(first2[..., 1].mean()), 0.7)

    def test_save_segment_writes_first_guide_only_for_fresh_segments(self):
        import comfy.nested_tensor

        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, "save_fg")
            os.makedirs(folder, exist_ok=True)
            v_lat = torch.zeros((1, 24, timing.tokens_for_frames(22), 2, 3))
            a_lat = torch.zeros((1, 32, 2, timing.ticks_for_frames(22)))
            latent = {"samples": comfy.nested_tensor.NestedTensor((v_lat, a_lat))}
            images = _ramp_frames(22, (0.2, 0.2, 0.9), (0.9, 0.2, 0.2), size=(32, 48))
            guide = _solid_frames(22, (0.95, 0.05, 0.05), size=(32, 48))

            # Fresh segment (context == 0) saves BOTH _first.png and _first_guide.png
            seq1 = nodes.SequenceRef("save_fg", folder, 1, None, None, None)
            seg1 = nodes.SegmentPlan(sequence=seq1, context_frames=0, carried_ticks=0, frames=22,
                                     latent_size=(2, 3), carried_video=None, carried_audio=None,
                                     box_order=["a"], timeline={"box": "a", "layout": "l1", "settings": {}})
            with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                nodes.H3C_SaveSegment.execute(seg1, latent, fps=24.0, crf=16, images=images, guide_frames=guide, write_full_video=False)
            manifest = store.load_manifest(folder)
            e1 = manifest["segments"][0]
            self.assertTrue(store.has_first_guide_frame(folder, e1))
            self.assertIsNotNone(store.load_first_frame(folder, e1))
            self.assertGreater(float(store.load_first_guide_frame(folder, e1)[..., 0].mean()), 0.85)

            # Continuing segment (context > 0) does NOT write _first_guide.png
            v2 = torch.zeros((1, 24, timing.tokens_for_frames(39), 2, 3))
            a2 = torch.zeros((1, 32, 2, timing.ticks_for_frames(39)))
            latent2 = {"samples": comfy.nested_tensor.NestedTensor((v2, a2))}
            images2 = _solid_frames(39, (0.4, 0.4, 0.4), size=(32, 48))
            guide2 = _solid_frames(39, (0.4, 0.4, 0.4), size=(32, 48))
            seq2 = nodes.SequenceRef("save_fg", folder, 2, e1, v_lat, a_lat)
            seg2 = nodes.SegmentPlan(sequence=seq2, context_frames=22, carried_ticks=0, frames=39,
                                     latent_size=(2, 3), carried_video=v_lat, carried_audio=a_lat,
                                     box_order=["a", "b"], timeline={"box": "b", "layout": "l2", "settings": {}})
            with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                nodes.H3C_SaveSegment.execute(seg2, latent2, fps=24.0, crf=16, images=images2, guide_frames=guide2, write_full_video=False)
            manifest2 = store.load_manifest(folder)
            e2 = manifest2["segments"][1]
            self.assertFalse(store.has_first_guide_frame(folder, e2))
            self.assertIsNotNone(store.load_first_frame(folder, e2))

    def test_full_video_loop_trim_at_24_48_72_fps_and_fingerprint(self):
        for fps in (24, 48, 72):
            with self.subTest(fps=fps), tempfile.TemporaryDirectory() as folder:
                e1 = _write_fake_segment(folder, 1, "a", frames=22, fps=fps, rgb=(0.8, 0.2, 0.2), end_rgb=(0.2, 0.8, 0.2))
                e2 = _write_fake_segment(folder, 2, "b", frames=22, fps=fps, rgb=(0.2, 0.8, 0.2), end_rgb=(0.8, 0.2, 0.2))
                manifest = {"version": 1, "name": "loop", "segments": [e1, e2], "takes": []}
                store.write_manifest(folder, manifest)

                fp_plain = store.full_video_fingerprint(folder, manifest, blend_seams=True, loop_trim=False)
                fp_loop = store.full_video_fingerprint(folder, manifest, blend_seams=True, loop_trim=True)
                self.assertNotEqual(fp_plain, fp_loop)
                self.assertEqual(fp_plain, store.full_video_fingerprint(folder, manifest, blend_seams=True))

                parts_plain = nodes.ordered_parts(manifest, loop_trim=False)
                parts_loop = nodes.ordered_parts(manifest, loop_trim=True)
                self.assertEqual([p[2] for p in parts_plain], [22, 22])
                self.assertEqual([p[2] for p in parts_loop], [22, 21])

                with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                    msg = nodes.rebuild_full_video(
                        folder, "loop", manifest, 16, kind="full", background=False, loop_trim=True
                    )
                self.assertIn("Full video:", msg)
                rec = store.current_full_video(folder, store.load_manifest(folder), key="full_video", blend_seams=True, loop_trim=True)
                self.assertIsNotNone(rec)
                self.assertIsNone(store.current_full_video(folder, store.load_manifest(folder), key="full_video", blend_seams=True, loop_trim=False))

                # Verify exact frame count on full video AND intact segment 2 MP4!
                mult = fps // 24
                with av.open(os.path.join(folder, rec["file"])) as c:
                    full_frames = [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]
                self.assertEqual(len(full_frames), (22 + 22 - 1) * mult)

                with av.open(os.path.join(folder, e2["video"]["file"])) as c:
                    seg2_frames = [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]
                self.assertEqual(len(seg2_frames), 22 * mult)

                # Preview (_sofar) must NEVER trim even if loop_trim=True is passed.
                with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                    nodes.rebuild_full_video(folder, "loop", manifest, 16, kind="preview", background=False, loop_trim=True)
                prev_rec = store.current_full_video(folder, store.load_manifest(folder), key="preview_video", blend_seams=False, loop_trim=False)
                self.assertIsNotNone(prev_rec)
                with av.open(os.path.join(folder, prev_rec["file"])) as c:
                    prev_frames = [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]
                self.assertEqual(len(prev_frames), (22 + 22) * mult)

    def test_track_output_loop_trim_and_fingerprint(self):
        with tempfile.TemporaryDirectory() as folder:
            e1 = _write_fake_segment(folder, 1, "A", frames=22, fps=24, rgb=(0.8, 0.1, 0.1))
            e2 = _write_fake_segment(folder, 2, "B", frames=22, fps=24, rgb=(0.1, 0.1, 0.8))
            manifest = {"version": 1, "name": "tloop", "segments": [e1, e2], "takes": []}
            t_plain = rules.parse(json.dumps(_doc(
                [
                    {"id": "A", "track": "v1", "start": 0, "frames": 22, "exact": True, "cut": True, "prompt": "A."},
                    {"id": "B", "track": "v1", "start": 22, "frames": 22, "exact": True, "cut": True, "prompt": "B."},
                ],
                tracks=[{"id": "v1", "type": "video", "name": "V1"}],
                requires=[tracks.FEATURE],
            )))
            t_loop = rules.parse(json.dumps(_doc(
                [
                    {"id": "A", "track": "v1", "start": 0, "frames": 22, "exact": True, "cut": True, "prompt": "A."},
                    {"id": "B", "track": "v1", "start": 22, "frames": 22, "exact": True, "cut": True, "prompt": "B.", "loop_to_start": True},
                ],
                tracks=[{"id": "v1", "type": "video", "name": "V1"}],
                requires=[tracks.FEATURE],
            )))
            self.assertNotEqual(
                track_output.fingerprint(folder, t_plain, manifest, "full"),
                track_output.fingerprint(folder, t_loop, manifest, "full"),
            )
            # so_far fingerprint is unaffected by loop_trim
            self.assertEqual(
                track_output.fingerprint(folder, t_plain, manifest, "so_far"),
                track_output.fingerprint(folder, t_loop, manifest, "so_far"),
            )
            rec, note = track_output.build(folder, "tloop", t_loop, manifest, 16, "full")
            self.assertIsNotNone(rec, note)
            self.assertEqual(rec["frames"], 43)
            self.assertEqual(rec["clock"], [[0, 43, 0, 1]])
            with av.open(os.path.join(folder, rec["file"])) as c:
                out_frames = [f for f in c.decode(video=0)]
            self.assertEqual(len(out_frames), 43)


class LoopAudioCrossfadeTests(unittest.TestCase):
    def test_cyclic_overlap_add_with_extra_tail_and_fallback_declick(self):
        sr = 8000
        # Build a signal starting at +0.6 and ending at -0.6, with extra_tail continuing smoothly from -0.6
        total = sr  # 1.0 s
        wave = torch.linspace(0.6, -0.6, total).unsqueeze(0).repeat(2, 1)
        tail = torch.full((2, round(0.042 * sr)), -0.6, dtype=torch.float32)

        smoothed = media.apply_loop_audio_crossfade(wave, sr, extra_tail=tail, crossfade_seconds=0.035)
        self.assertEqual(smoothed.shape, wave.shape)
        # Wrap seam (smoothed[-1] -> smoothed[0]) is now continuous (jump < 0.01 instead of 1.2!)
        self.assertLess(float((smoothed[:, 0] - smoothed[:, -1]).abs().max()), 0.01)
        # Samples well past the 35 ms crossfade remain bit-identical
        fade = round(0.035 * sr)
        self.assertTrue(torch.allclose(smoothed[:, fade + 5:], wave[:, fade + 5:]))

        # Fallback (extra_tail=None): +/-3 ms symmetric wrap de-click reduces the 1.2 step jump cleanly
        declicked = media.apply_loop_audio_crossfade(wave, sr, extra_tail=None)
        self.assertEqual(declicked.shape, wave.shape)
        self.assertLess(float((declicked[:, 0] - declicked[:, -1]).abs().max()), 0.15)
        half = round(0.003 * sr)
        self.assertTrue(torch.allclose(declicked[:, half + 2:total - half - 2], wave[:, half + 2:total - half - 2]))

    def test_loop_audio_crossfade_shapes_empty_and_short_edge_cases(self):
        sr = 8000
        # 1D mono [S]
        w1d = torch.linspace(0.5, -0.5, sr)
        t1d = torch.full((round(0.042 * sr),), -0.5)
        out1d = media.apply_loop_audio_crossfade(w1d, sr, extra_tail=t1d)
        self.assertEqual(out1d.shape, w1d.shape)
        self.assertFalse(torch.isnan(out1d).any())
        self.assertLess(float(abs(out1d[0] - out1d[-1])), 0.01)

        # 2D mono [1, S]
        w_m = w1d.unsqueeze(0)
        out_m = media.apply_loop_audio_crossfade(w_m, sr, extra_tail=t1d.unsqueeze(0))
        self.assertEqual(out_m.shape, (1, sr))
        self.assertLess(float((out_m[:, 0] - out_m[:, -1]).abs().max()), 0.01)

        # 3D batch [1, 2, S] and [2, 2, S] (both with extra_tail and fallback de-click)
        w3d_1 = torch.linspace(0.6, -0.6, sr).view(1, 1, sr).repeat(1, 2, 1)
        t3d_1 = torch.full((1, 2, round(0.042 * sr)), -0.6)
        out3d_1 = media.apply_loop_audio_crossfade(w3d_1, sr, extra_tail=t3d_1)
        self.assertEqual(out3d_1.shape, (1, 2, sr))
        self.assertLess(float((out3d_1[:, :, 0] - out3d_1[:, :, -1]).abs().max()), 0.01)

        w3d_2 = torch.stack([
            torch.linspace(0.6, -0.6, sr).unsqueeze(0).repeat(2, 1),
            torch.linspace(-0.4, 0.4, sr).unsqueeze(0).repeat(2, 1),
        ], dim=0)
        t3d_2 = torch.stack([
            torch.full((2, round(0.042 * sr)), -0.6),
            torch.full((2, round(0.042 * sr)), 0.4),
        ], dim=0)
        out3d_2 = media.apply_loop_audio_crossfade(w3d_2, sr, extra_tail=t3d_2)
        self.assertEqual(out3d_2.shape, (2, 2, sr))
        self.assertLess(float((out3d_2[:, :, 0] - out3d_2[:, :, -1]).abs().max()), 0.01)

        out3d_fb = media.apply_loop_audio_crossfade(w3d_2, sr, extra_tail=None)
        self.assertEqual(out3d_fb.shape, (2, 2, sr))
        self.assertLess(float((out3d_fb[:, :, 0] - out3d_fb[:, :, -1]).abs().max()), 0.15)

        # Empty tensors: [0, S], [2, 0], [0, 2, S], [1, 0, S] -> no crash, exact shape preserved
        for shape in ((0, 100), (2, 0), (0, 2, 100), (1, 0, 100), (1, 2, 0), (2,)):
            empty = torch.zeros(shape, dtype=torch.float32)
            res = media.apply_loop_audio_crossfade(empty, sr, extra_tail=t3d_1)
            self.assertEqual(tuple(res.shape), shape)
            res_fb = media.apply_loop_audio_crossfade(empty, sr, extra_tail=None)
            self.assertEqual(tuple(res_fb.shape), shape)

        # Short < 35 ms audio (20 ms = 160 samples at 8000 Hz): clamps fade to total // 4 cleanly without error
        short_len = round(0.020 * sr)
        w_short = torch.linspace(0.5, -0.5, short_len).unsqueeze(0).repeat(2, 1)
        t_short = torch.full((2, round(0.042 * sr)), -0.5)
        out_short = media.apply_loop_audio_crossfade(w_short, sr, extra_tail=t_short, crossfade_seconds=0.035)
        self.assertEqual(out_short.shape, (2, short_len))
        self.assertFalse(torch.isnan(out_short).any())
        self.assertLess(float((out_short[:, 0] - out_short[:, -1]).abs().max()), 0.05)

    def test_generated_audio_and_soundtrack_loop_wrap(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            # Segment 1 constant +0.5, Segment 2 constant -0.5; trimming 1 frame leaves 41.67 ms tail of -0.5!
            w1 = torch.full((2, timing.sample_at_frame(22, sr)), 0.5)
            w2 = torch.full((2, timing.sample_at_frame(22, sr)), -0.5)
            e1 = _write_fake_segment(folder, 1, "a", frames=22, sample_rate=sr, waveform=w1)
            e2 = _write_fake_segment(folder, 2, "b", frames=22, sample_rate=sr, waveform=w2)
            manifest = {"version": 1, "name": "aud", "segments": [e1, e2], "takes": []}
            parts = nodes.ordered_parts(manifest, loop_trim=True)
            out_wave, out_sr = nodes._generated_audio(folder, parts, loop_wrap=True)
            self.assertEqual(out_sr, sr)
            self.assertEqual(out_wave.shape[1], timing.sample_at_frame(43, sr))
            # Because the trimmed -0.5 tail crossfaded into sample 0, sample 0 starts near -0.5 (continuous with sample -1!)
            self.assertLess(float((out_wave[:, 0] - out_wave[:, -1]).abs().max()), 0.02)

        # Soundtrack place() with loop_wrap=True
        n_src = timing.sample_at_frame(60, sr)
        src_wave = torch.linspace(0.5, -0.5, n_src).unsqueeze(0).unsqueeze(0).repeat(1, 2, 1)
        clips = [{"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 2.5}]
        sources = {"audio1": {"waveform": src_wave, "sample_rate": sr}}
        st_parts = [{"frames": 43, "coverage": [{"box": "a", "first": 0, "frames": 22}, {"box": "b", "first": 0, "frames": 21}]}]
        placed_plain, _ = audio_tracks.place(clips, sources, st_parts, loop_wrap=False)
        placed_loop, _ = audio_tracks.place(clips, sources, st_parts, loop_wrap=True)
        self.assertEqual(placed_plain.shape, placed_loop.shape)
        self.assertGreater(float((placed_plain[:, 0] - placed_plain[:, -1]).abs().max()), 0.4)
        self.assertLess(float((placed_loop[:, 0] - placed_loop[:, -1]).abs().max()), 0.05)


class LoopResolutionGenerationAndStatusTests(unittest.TestCase):
    def test_frame0_priority_chain_and_aspect_crop_disabled_match(self):
        with tempfile.TemporaryDirectory() as folder:
            # Segment 1 has _first_guide.png (red), _mem.zip (green), _first.png (blue), mp4 (yellow)
            e1 = _write_fake_segment(
                folder, 1, "a", frames=22, rgb=(0.9, 0.9, 0.0),
                save_first=True, save_guide=True, save_mem=True,
            )
            # Overwrite _first.png to pure blue to verify priority cleanly
            store.save_first_frame(folder, e1, _solid_frames(1, (0.0, 0.0, 1.0))[0])
            manifest = {"version": 1, "name": "prio", "segments": [e1], "takes": []}
            parsed = rules.parse(json.dumps(_doc([
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True},
            ])))

            info = timeline_node._resolve_loop_source(folder, "prio", parsed, manifest, context=39)
            self.assertEqual(info["source_kind"], "segment")
            self.assertTrue(info["ready"])

            # 1) Prefers _first_guide.png (red)
            img1 = timeline_node._load_loop_target_image(folder, parsed, manifest, info, {}, {}, 48, 32)
            self.assertGreater(float(img1[..., 0].mean()), 0.8)

            # 2) Remove _first_guide.png -> falls back to _mem.zip 000000.jpg (green)
            os.remove(os.path.join(folder, "seg_0001_first_guide.png"))
            img2 = timeline_node._load_loop_target_image(folder, parsed, manifest, info, {}, {}, 48, 32)
            self.assertGreater(float(img2[..., 1].mean()), 0.8)

            # 3) Remove _mem.zip -> falls back to _first.png (blue)
            os.remove(os.path.join(folder, "seg_0001_mem.zip"))
            img3 = timeline_node._load_loop_target_image(folder, parsed, manifest, info, {}, {}, 48, 32)
            self.assertGreater(float(img3[..., 2].mean()), 0.8)

            # 4) Remove _first.png -> falls back to PyAV MP4 frame 0 (yellow)
            os.remove(os.path.join(folder, "seg_0001_first.png"))
            img4 = timeline_node._load_loop_target_image(folder, parsed, manifest, info, {}, {}, 48, 32)
            self.assertGreater(float(img4[..., 0].mean()), 0.7)
            self.assertGreater(float(img4[..., 1].mean()), 0.7)

            # 5) Aspect-mismatch resize parity across FLF2VA (crop="disabled") AND REF2VA (crop="center"):
            # Wide image (16x64): red far-left strip, green center square, blue far-right strip.
            wide = torch.zeros((1, 16, 64, 3), dtype=torch.float32)
            wide[:, :, :8, 0] = 1.0       # red far-left strip (preserved by disabled, cropped by center)
            wide[:, :, 16:48, 1] = 1.0    # green center region (preserved by center crop)
            wide[:, :, -8:, 2] = 1.0      # blue far-right strip (preserved by disabled, cropped by center)

            # FLF2VA 1-clip loop -> crop="disabled" matches MiniMaxH3ImageToVideo first_frame
            single_flf = rules.parse(json.dumps(_doc([
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True, "first": "image1", "loop_to_start": True},
            ])))
            s_info = timeline_node._resolve_loop_source(folder, "prio", single_flf, {"segments": []}, context=39)
            self.assertEqual(s_info["source_kind"], "slot")
            stretched = timeline_node._load_loop_target_image(
                folder, single_flf, {"segments": []}, s_info, {"image1": wide}, {}, 32, 32, context=39
            )
            self.assertEqual(tuple(stretched.shape), (1, 32, 32, 3))
            self.assertGreater(float(stretched[0, :, 0, 0].mean()), 0.8)
            self.assertGreater(float(stretched[0, :, -1, 2].mean()), 0.8)

            # REF2VA 1-clip loop (mentions @image2) -> crop="center" matches MiniMaxH3AddGuide Frame 0
            single_ref = rules.parse(json.dumps(_doc([
                {"id": "a", "frames": 22, "prompt": "A with @image2.", "cut": True, "first": "image1", "loop_to_start": True},
            ])))
            self.assertEqual(rules.box_slots(single_ref, 0, 39).mode, "ref2va")
            r_info = timeline_node._resolve_loop_source(folder, "prio", single_ref, {"segments": []}, context=39)
            cropped = timeline_node._load_loop_target_image(
                folder, single_ref, {"segments": []}, r_info, {"image1": wide}, {}, 32, 32, context=39
            )
            self.assertEqual(tuple(cropped.shape), (1, 32, 32, 3))
            # Center crop drops red/blue outer strips and keeps only the green center!
            self.assertLess(float(cropped[0, :, 0, 0].mean()), 0.1)
            self.assertLess(float(cropped[0, :, -1, 2].mean()), 0.1)
            self.assertGreater(float(cropped[0, :, :, 1].mean()), 0.8)

            # 6) Clip 1 pinned to a continuing take (`context_frames > 0`) MUST load played frame 0 (`ctx`), NOT context frame 0!
            e_cont = _write_fake_segment(
                folder, 3, "a", frames=39, context_frames=22, rgb=(0.0, 0.0, 1.0),
                created="2026-12-16T12:22:00", save_first=True, save_mem=False,
            )
            # Build _mem.zip with RED at generated frame 0 (carried context) and GREEN at generated frame 24;
            # ctx=22 isn't in default picks (0, 12, 17, 24, 34, 38) -> must NOT read red frame 0, must fall back to blue _first.png!
            raw_cont = torch.zeros((39, 32, 48, 3), dtype=torch.float32)
            raw_cont[:22, ..., 0] = 1.0   # carried context is RED
            raw_cont[22:, ..., 1] = 1.0   # played frames are GREEN
            store.save_memory_frames(folder, e_cont, raw_cont)
            manifest_cont = {"version": 1, "name": "prio", "segments": [e_cont], "takes": []}
            info_cont = timeline_node._resolve_loop_source(folder, "prio", parsed, manifest_cont, context=39)
            img_cont_fallback = timeline_node._load_loop_target_image(folder, parsed, manifest_cont, info_cont, {}, {}, 48, 32)
            self.assertLess(float(img_cont_fallback[..., 0].mean()), 0.1)   # NOT carried red frame 0!
            self.assertGreater(float(img_cont_fallback[..., 2].mean()), 0.8)  # fell back to blue _first.png

            # Now test when ctx IS cached in _mem.zip (e.g., context_frames=24, a multiple of 12) -> loads GREEN played frame 0 from _mem.zip!
            e_cont24 = _write_fake_segment(
                folder, 4, "a", frames=56, context_frames=24, rgb=(0.0, 0.0, 1.0),
                created="2026-12-16T12:24:00", save_first=True, save_mem=False,
            )
            raw_cont24 = torch.zeros((56, 32, 48, 3), dtype=torch.float32)
            raw_cont24[:24, ..., 0] = 1.0   # carried context is RED
            raw_cont24[24:, ..., 1] = 1.0   # played frames are GREEN
            store.save_memory_frames(folder, e_cont24, raw_cont24)
            manifest_cont24 = {"version": 1, "name": "prio", "segments": [e_cont24], "takes": []}
            info_cont24 = timeline_node._resolve_loop_source(folder, "prio", parsed, manifest_cont24, context=39)
            img_cont24 = timeline_node._load_loop_target_image(folder, parsed, manifest_cont24, info_cont24, {}, {}, 48, 32)
            self.assertLess(float(img_cont24[..., 0].mean()), 0.1)    # NOT carried red frame 0!
            self.assertGreater(float(img_cont24[..., 1].mean()), 0.8)  # loaded green played frame 0 (index 24) from _mem.zip!

    def test_status_loop_contract_staleness_tail_trim_and_zero_pyav(self):
        with tempfile.TemporaryDirectory() as folder:
            known = {"width": 48, "height": 32, "context_frames": 39, "carry_audio": False, "ref_image_size": "match"}
            doc = _doc([
                {"id": "a", "frames": 22, "prompt": "Clip 1.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "Clip 2.", "cut": True, "loop_to_start": True},
            ])
            parsed = rules.parse(json.dumps(doc))
            settings_fresh = rules.box_settings(True, "t2va", 48, 32, 39, False, "match")
            settings_loop = rules.box_settings(True, "flf2va", 48, 32, 39, False, "match")
            e1 = _write_fake_segment(
                folder, 1, "a", frames=22, layout=rules.layout_key(parsed, 0, 39),
                settings=settings_fresh, created="2026-12-16T12:00:01",
            )
            loop_info_1 = timeline_node._resolve_loop_source(folder, "seq", parsed, {"segments": [e1]}, context=39)
            e2 = _write_fake_segment(
                folder, 2, "b", frames=22, layout=rules.layout_key(parsed, 1, 39),
                settings=settings_loop, loop_source=loop_info_1["source_record"], created="2026-12-16T12:00:02",
            )
            manifest = {"version": 1, "name": "seq", "segments": [e1, e2], "takes": []}
            store.write_manifest(folder, manifest)
            entries = {1: e1, 2: e2}
            is_done, reasons = timeline_node.status_test(parsed, folder, entries, known, 39, manifest=manifest)

            # Status must perform ZERO PyAV decode!
            with mock.patch("av.open", side_effect=AssertionError("PyAV decode forbidden in status")):
                st = timeline_node._status("seq", folder, parsed, manifest, is_done, reasons, known=known, materialize=False)

            self.assertIn("loop", st)
            self.assertEqual(
                set(st["loop"].keys()),
                {"enabled", "box_index", "box_id", "source_box_index", "source_box_id",
                 "source_kind", "ready", "stale", "trim_active", "reason", "preview"},
            )
            self.assertTrue(st["loop"]["enabled"])
            self.assertEqual(st["loop"]["box_index"], 1)
            self.assertEqual(st["loop"]["box_id"], "b")
            self.assertEqual(st["loop"]["source_box_index"], 0)
            self.assertEqual(st["loop"]["source_box_id"], "a")
            self.assertEqual(st["loop"]["source_kind"], "segment")
            self.assertTrue(st["loop"]["ready"])
            self.assertFalse(st["loop"]["stale"])
            self.assertTrue(st["loop"]["trim_active"])
            self.assertIsNotNone(st["loop"]["preview"])
            self.assertTrue(st["boxes"][1]["loop_to_start"])
            self.assertEqual(st["boxes"][1]["status"], "done")
            self.assertEqual(st["seconds"], round(43 / 24.0, 2))

            # Re-render Clip 1 (new `created`) -> Clip 2 immediately becomes outdated + stale_loop seam warning!
            e1_new = dict(e1, created="2026-12-16T12:05:00")
            manifest2 = {"version": 1, "name": "seq", "segments": [e1_new, e2], "takes": []}
            entries2 = {1: e1_new, 2: e2}
            is_done2, reasons2 = timeline_node.status_test(parsed, folder, entries2, known, 39, manifest=manifest2)
            st2 = timeline_node._status("seq", folder, parsed, manifest2, is_done2, reasons2, known=known, materialize=False)
            self.assertTrue(st2["loop"]["stale"])
            self.assertEqual(st2["boxes"][1]["status"], "outdated")
            self.assertEqual(st2["boxes"][1]["reason"], "Box 1's first frame changed since this looped clip was rendered.")
            warn_kinds = [w["kind"] for w in st2["boxes"][1].get("seam_warnings", [])]
            self.assertIn("stale_loop", warn_kinds)

            # Trimming tail of Clip 2 emits loop_tail_trimmed warning and sets trim_active=False!
            doc_trim = _doc(
                [
                    {"id": "a", "frames": 22, "prompt": "Clip 1.", "cut": True},
                    {"id": "b", "frames": 22, "prompt": "Clip 2.", "cut": True, "loop_to_start": True, "trim_out": 20},
                ],
                requires=[rules.CLIP_EDITS_FEATURE],
            )
            parsed_trim = rules.parse(json.dumps(doc_trim))
            is_done3, reasons3 = timeline_node.status_test(parsed_trim, folder, entries, known, 39, manifest=manifest)
            st3 = timeline_node._status("seq", folder, parsed_trim, manifest, is_done3, reasons3, known=known, materialize=False)
            self.assertFalse(st3["loop"]["trim_active"])
            self.assertIn("loop_tail_trimmed", [w["kind"] for w in st3["boxes"][1].get("seam_warnings", [])])

    def test_execute_injects_loop_last_frame_and_persists_loop_source(self):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, "loop_exec")
            os.makedirs(folder, exist_ok=True)
            doc = _doc([
                {"id": "a", "frames": 22, "prompt": "Clip 1.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "Clip 2.", "cut": True, "loop_to_start": True},
            ])
            parsed = rules.parse(json.dumps(doc))
            e1 = _write_fake_segment(
                folder, 1, "a", frames=22, rgb=(0.95, 0.1, 0.1),
                layout=rules.layout_key(parsed, 0, 39),
                settings=rules.box_settings(True, "t2va", 48, 32, 39, False, "match"),
            )
            store.write_manifest(folder, {"version": 1, "name": "loop_exec", "segments": [e1], "takes": []})

            captured = {}

            def fake_encode(plan, clip, vae, audio_vae, width, height, ref_image_size, images, audios, *a, **kw):
                captured["plan"] = plan
                captured["endpoint_images"] = kw.get("endpoint_images")
                v = torch.zeros((1, 24, timing.tokens_for_frames(plan.generated), 2, 3))
                au = torch.zeros((1, 32, 2, timing.ticks_for_frames(plan.generated)))
                import comfy.nested_tensor
                return [[torch.zeros(1), {}]], {"samples": comfy.nested_tensor.NestedTensor((v, au))}

            with mock.patch("h3_continuity.nodes.sequences_root", lambda: root), \
                 mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                 mock.patch("h3_continuity.conditioning.encode", side_effect=fake_encode):
                out = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="loop_exec", width=48, height=32,
                    context_frames=39, carry_audio=False, ref_image_size="match",
                    timeline=json.dumps(doc),
                )
            segment = out.args[3]
            self.assertIn("last", captured["endpoint_images"])
            self.assertGreater(float(captured["endpoint_images"]["last"][..., 0].mean()), 0.85)
            self.assertEqual(captured["plan"].slots.mode, "flf2va")
            self.assertEqual(segment.timeline["loop_source"]["kind"], "segment")
            self.assertEqual(segment.timeline["loop_source"]["box"], "a")
            self.assertTrue(segment.timeline["loop_trim"])

            # Multi-clip ref2va also injects endpoint_images["last"]
            doc_ref = _doc([
                {"id": "a", "frames": 22, "prompt": "Clip 1.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "Clip 2 with @image1.", "cut": True, "loop_to_start": True},
            ])
            captured.clear()
            with mock.patch("h3_continuity.nodes.sequences_root", lambda: root), \
                 mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                 mock.patch("h3_continuity.conditioning.encode", side_effect=fake_encode):
                timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="loop_exec", width=48, height=32,
                    context_frames=39, carry_audio=False, ref_image_size="match",
                    timeline=json.dumps(doc_ref), images={"image1": _solid_frames(1, (0.2, 0.8, 0.2), size=(32, 48))},
                )
            self.assertEqual(captured["plan"].slots.mode, "ref2va")
            self.assertIn("last", captured["endpoint_images"])

            # Out-of-order render_box on Clip 2 when Clip 1 is missing raises clear error
            empty_dir = os.path.join(root, "empty_seq")
            os.makedirs(empty_dir, exist_ok=True)
            doc_ooo = _doc([
                {"id": "a", "frames": 22, "prompt": "Clip 1.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "Clip 2.", "cut": True, "loop_to_start": True},
            ], render_box=2)
            with mock.patch("h3_continuity.nodes.sequences_root", lambda: root), \
                 mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                with self.assertRaisesRegex(ValueError, "Render Box 1"):
                    timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name="empty_seq", width=48, height=32,
                        context_frames=39, carry_audio=False, ref_image_size="match",
                        timeline=json.dumps(doc_ooo),
                    )

            # Clip 1 edited loop sources: trim_in > 0 and freeze["source_frame"] pick the exact frame and change fingerprint!
            e1_ramp = _write_fake_segment(
                folder, 1, "a", frames=22, rgb=(0.0, 0.0, 0.0), end_rgb=(1.0, 1.0, 1.0),
                layout=rules.layout_key(parsed, 0, 39),
                settings=rules.box_settings(True, "t2va", 48, 32, 39, False, "match"),
            )
            store.write_manifest(folder, {"version": 1, "name": "loop_exec", "segments": [e1_ramp], "takes": []})
            doc_trim1 = _doc(
                [
                    {"id": "a", "frames": 22, "prompt": "Clip 1.", "cut": True, "trim_in": 18},
                    {"id": "b", "frames": 22, "prompt": "Clip 2.", "cut": True, "loop_to_start": True},
                ],
                requires=[rules.CLIP_EDITS_FEATURE],
            )
            p_trim1 = rules.parse(json.dumps(doc_trim1))
            info_t = timeline_node._resolve_loop_source(folder, "loop_exec", p_trim1, {"segments": [e1_ramp]}, context=39)
            self.assertEqual(info_t["source_record"]["trim_in"], 18)
            img_t = timeline_node._load_loop_target_image(folder, p_trim1, {"segments": [e1_ramp]}, info_t, {}, {}, 48, 32)
            # Frame 18 of 0..1 ramp should be bright (~0.85), much brighter than frame 0 (~0.0)
            self.assertGreater(float(img_t.mean()), 0.7)

            with mock.patch("h3_continuity.nodes.sequences_root", lambda: root):
                fp_a = timeline_node.H3C_Timeline.fingerprint_inputs("loop_exec", timeline=json.dumps(doc))
                fp_b = timeline_node.H3C_Timeline.fingerprint_inputs("loop_exec", timeline=json.dumps(doc_trim1))
                self.assertNotEqual(fp_a, fp_b)

            # 1-clip loop execution sets loop_media hash and stretches first slot with crop="disabled"
            one_dir = os.path.join(root, "one_loop")
            os.makedirs(one_dir, exist_ok=True)
            doc_one = _doc([
                {"id": "a", "frames": 22, "prompt": "Loop.", "cut": True, "first": "image1", "loop_to_start": True},
            ])
            wide_img = torch.zeros((1, 16, 64, 3), dtype=torch.float32)
            wide_img[:, :, :8, 0] = 1.0
            captured.clear()
            with mock.patch("h3_continuity.nodes.sequences_root", lambda: root), \
                 mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                 mock.patch("h3_continuity.conditioning.encode", side_effect=fake_encode):
                out_one = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="one_loop", width=32, height=32,
                    context_frames=39, carry_audio=False, ref_image_size="match",
                    timeline=json.dumps(doc_one), images={"image1": wide_img},
                )
            seg_one = out_one.args[3]
            self.assertEqual(seg_one.timeline["loop_source"]["kind"], "slot")
            self.assertTrue(seg_one.timeline.get("loop_media"))
            self.assertEqual(tuple(captured["endpoint_images"]["last"].shape), (1, 32, 32, 3))
            self.assertGreater(float(captured["endpoint_images"]["last"][0, :, 0, 0].mean()), 0.8)


class LoopDownstreamIntegrationTests(unittest.TestCase):
    def test_protection_suppresses_capstone_while_keeping_clip1_anchor(self):
        with tempfile.TemporaryDirectory() as folder:
            parsed = rules.parse(json.dumps(_doc([
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 17, "prompt": "B.", "cut": False, "loop_to_start": True},
            ])))
            e1 = _write_fake_segment(folder, 1, "a", frames=22)
            info = protection.source_info(parsed, 1, {1: e1}, lambda i, e: True, [], 0, folder=folder)
            self.assertEqual(info["status"], "ready")
            self.assertEqual(info["mode"], "continuation")
            self.assertEqual(info["source"]["stem"], e1["stem"])
            self.assertIn("Loop to start", info["capstone_suppressed"])

    def test_stills_and_still_prompt_preparation_reject_and_omit_loop_last(self):
        doc = _doc([
            {"id": "a", "frames": 22, "prompt": "Opening scene.", "cut": True, "first": "image1"},
            {"id": "b", "frames": 22, "prompt": "Closing scene.", "cut": True, "last": "image2", "loop_to_start": True},
        ])
        with tempfile.TemporaryDirectory() as root, mock.patch("h3_continuity.nodes.sequences_root", lambda: root):
            src = stills.sources({"name": "s", "timeline": json.dumps(doc), "box": "b", "target": {"kind": "last"}})
            self.assertTrue(src["ok"])
            self.assertTrue(src["disabled_by_loop_to_start"])
            self.assertEqual(src["delegated_to"], {"box": "a", "clip": 1, "target": {"kind": "first"}})

            prep = stills.prepare({"name": "s", "timeline": json.dumps(doc), "box": "b", "target": {"kind": "last"}})
            self.assertFalse(prep["ok"])
            self.assertIn("Loop to start", prep["error"])

            ctx = stills.resolve_continuity_context({"name": "s", "timeline": json.dumps(doc), "box": "b", "target": {"kind": "last"}})
            self.assertIsNone(ctx[0])

        planned = still_prompt_preparation.plan(doc)
        ids = [item["id"] for item in planned["prompts"]]
        self.assertIn("a:first", ids)
        self.assertIn("b:first", ids)
        self.assertNotIn("b:last", ids)
        proj = still_prompt_preparation.projection(doc)
        self.assertFalse(proj["boxes"][0]["loop_to_start"])
        self.assertTrue(proj["boxes"][1]["loop_to_start"])

    def test_regeneration_includes_looped_last_clip_when_clip1_rebuilds(self):
        with tempfile.TemporaryDirectory() as folder:
            parsed = rules.parse(json.dumps(_doc([
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 17, "prompt": "B.", "cut": False},
                {"id": "c", "frames": 22, "prompt": "C.", "cut": True, "loop_to_start": True},
            ])))
            e1 = _write_fake_segment(folder, 1, "a", frames=22, context_frames=0)
            e2 = _write_fake_segment(folder, 2, "b", frames=39, context_frames=22)
            e3 = _write_fake_segment(folder, 3, "c", frames=22, context_frames=0)
            store.write_manifest(folder, {"version": 1, "name": "reg", "segments": [e1, e2, e3], "takes": []})
            known = {"width": 48, "height": 32, "context_frames": 22, "carry_audio": True, "ref_image_size": "match"}
            res = regeneration.inspect(folder, parsed, known, "a", rebuild=True)
            self.assertTrue(res["needs_rebuild"])
            affected_ids = [item["id"] for item in res["affected"]]
            self.assertIn("b", affected_ids)
            self.assertIn("c", affected_ids)

    def test_flatten_preserves_or_clears_loop_to_start_and_saves_first_frame(self):
        # Preserved when tail is intact; cleared when trim_out cut off the closing frame.
        tl_keep = rules.parse(json.dumps(_doc(
            [
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True, "trim_in": 5},
            ],
            requires=[rules.CLIP_EDITS_FEATURE],
        )))
        flatten._apply_flattened_box_state(tl_keep, 1, 17)
        self.assertTrue(tl_keep.boxes[1].loop_to_start)

        tl_clear = rules.parse(json.dumps(_doc(
            [
                {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
                {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True, "trim_out": 17},
            ],
            requires=[rules.CLIP_EDITS_FEATURE],
        )))
        flatten._apply_flattened_box_state(tl_clear, 1, 17)
        self.assertFalse(tl_clear.boxes[1].loop_to_start)

        # flatten_instant_cpu writes <stem>_first.png
        with tempfile.TemporaryDirectory() as folder:
            tl = rules.parse(json.dumps(_doc([{"id": "a", "frames": 22, "prompt": "A.", "cut": True}])))
            e1 = _write_fake_segment(folder, 1, "a", frames=22, rgb=(0.9, 0.2, 0.2), end_rgb=(0.2, 0.2, 0.9), save_first=False)
            manifest = {"version": 1, "name": "flt", "segments": [e1], "takes": []}
            store.write_manifest(folder, manifest)
            res = flatten.flatten_instant_cpu(folder, tl, manifest, 0)
            self.assertTrue(res["ok"])
            first = store.load_first_frame(folder, res["entry"])
            self.assertIsNotNone(first)
            self.assertGreater(float(first[..., 0].mean()), 0.7)

    def test_managed_api_contracts_planning_and_artifacts(self):
        # Contracts accept loop_to_start boolean on box
        tl_json = _doc([
            {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
            {"id": "b", "frames": 22, "prompt": "B.", "cut": True, "loop_to_start": True},
        ])
        api_contracts.validate("timeline", tl_json)

        # Planner._units adds box:a dependency to box:b and plan subtracts 1 frame from total_frames
        prepared = {
            "timeline": tl_json,
            "settings": {"width": 48, "height": 32, "context_frames": 39, "carry_audio": False, "ref_image_size": "match", "audio_context_frames": 0},
            "assets": [],
            "boxes": [
                {"id": "a", "frames": 22, "generated": 22, "carried": 0, "delivered_range": [0, 22], "generated_range": [0, 22]},
                {"id": "b", "frames": 22, "generated": 22, "carried": 0, "delivered_range": [22, 44], "generated_range": [22, 44]},
            ],
            "fingerprint": "a" * 64,
        }
        project = {
            "id": "proj_1",
            "revision": 1,
            "profile": "prof_1",
            "profile_sha256": "b" * 64,
            "sequence": "seq_api",
            "authored": {"timeline": tl_json},
            "prepared": prepared,
            "assets": [],
        }

        class _FakeRecords:
            def get_blob_record(self, *a, **k):
                raise api_contracts.APIError("not_found", "not found", status=404)

        class _FakeAssets:
            records = _FakeRecords()

            def resolve(self, *a, **k):
                return []

        class _FakeProfiles:
            def get(self, *a, **k):
                return {}

            def prepare(self, *a, **k):
                return prepared

        def fake_status(_body):
            return {
                "ok": True,
                "boxes": [{"id": "a", "status": "next"}, {"id": "b", "status": "pending"}],
                "unit_evidence": {},
                "manifest_sha256": "c" * 64,
            }

        planner = api_planning.Planner(_FakeProfiles(), _FakeAssets(), fake_status)
        units = planner._units(project)
        by_id = {u["id"]: u for u in units}
        self.assertIn("box:a", by_id["box:b"]["dependencies"])
        plan = planner.plan(project, {"kind": "all"})
        self.assertEqual(plan["total_frames"], 43)
        self.assertEqual(plan["splice_ranges"][-1]["range"], [22, 43])

        # Multi-clip with 1-frame exact looped last clip pops the 1-frame final range so splice_ranges aligns with total_frames!
        tl_1f_tail = _doc([
            {"id": "a", "frames": 22, "prompt": "A.", "cut": True},
            {"id": "b", "frames": 1, "exact": True, "prompt": "B.", "cut": True, "loop_to_start": True},
        ])
        prep_1f = {
            **prepared,
            "timeline": tl_1f_tail,
            "boxes": [
                prepared["boxes"][0],
                {"id": "b", "frames": 1, "generated": 22, "carried": 0, "delivered_range": [22, 23], "generated_range": [22, 44]},
            ],
        }
        proj_1f = {**project, "authored": {"timeline": tl_1f_tail}, "prepared": prep_1f}
        class _FakeProfiles1f(_FakeProfiles):
            def prepare(self, *a, **k):
                return prep_1f
        plan_1f = api_planning.Planner(_FakeProfiles1f(), _FakeAssets(), fake_status).plan(proj_1f, {"kind": "all"})
        self.assertEqual(plan_1f["total_frames"], 22)
        self.assertEqual(len(plan_1f["splice_ranges"]), 1)
        self.assertEqual(plan_1f["splice_ranges"][-1]["range"], [0, 22])

        # Invalid 1-clip loop without First frame is blocked in Planner._units
        bad_tl = _doc([{"id": "a", "frames": 22, "prompt": "A.", "cut": True, "loop_to_start": True}])
        bad_proj = {**project, "prepared": {**prepared, "timeline": bad_tl, "boxes": [prepared["boxes"][0]]}}
        bad_units = planner._units(bad_proj)
        self.assertIn("First frame", bad_units[0].get("blocked_reason", ""))

        # Artifacts.finalize verifies looped full_video exact frame count at 24 fps AND 48 fps!
        for out_fps in (24, 48):
            with self.subTest(api_fps=out_fps), tempfile.TemporaryDirectory() as tmp:
                out_root = Path(tmp) / "output"
                seq_folder = out_root / "h3_sequences" / "seq_api"
                seq_folder.mkdir(parents=True, exist_ok=True)
                rec_root = Path(tmp) / "records"
                rec_root.mkdir(parents=True, exist_ok=True)

                parsed_api = rules.parse(json.dumps(tl_json))
                s_a = rules.box_settings(True, "t2va", 48, 32, 39, False, "match")
                s_b = rules.box_settings(True, "flf2va", 48, 32, 39, False, "match")
                e1 = _write_fake_segment(
                    str(seq_folder), 1, "a", frames=22, fps=out_fps,
                    layout=rules.layout_key(parsed_api, 0, 39), settings=s_a,
                )
                l_info = timeline_node._resolve_loop_source(str(seq_folder), "seq_api", parsed_api, {"segments": [e1]}, context=39)
                e2 = _write_fake_segment(
                    str(seq_folder), 2, "b", frames=22, fps=out_fps,
                    layout=rules.layout_key(parsed_api, 1, 39), settings=s_b,
                    loop_source=l_info["source_record"],
                )
                manifest = {"version": 1, "name": "seq_api", "segments": [e1, e2], "takes": []}
                store.write_manifest(str(seq_folder), manifest)

                class _MemRecords:
                    def __init__(self, root):
                        self.root = root
                        self.blobs = {}

                    def get_blob_record(self, kind, key):
                        return copy.deepcopy(self.blobs[(kind, key)])

                    def put_immutable_blob_record(self, kind, record):
                        self.blobs[(kind, record["id"])] = copy.deepcopy(record)

                import copy
                records = _MemRecords(rec_root)
                art = api_artifacts.Artifacts(records, out_root)
                proj_fps = {**project, "profile_snapshot": {"output_fps": out_fps}}
                plan_fps = planner.plan(proj_fps, {"kind": "all"})

                with mock.patch("h3_continuity.nodes.sequences_root", lambda: str(out_root / "h3_sequences")), \
                     mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                    ns = api_planning.native_status(art._body(proj_fps))
                    for u in plan_fps["units"]:
                        records.blobs[("unit", f"proj_1:{u['id']}")] = {
                            "id": f"proj_1:{u['id']}",
                            "verified": True,
                            "input_sha256": u["input_sha256"],
                            "native_sha256": ns["unit_evidence"][u["id"]],
                        }

                    class _FakeNative:
                        def status(self, proj, **kw):
                            return timeline_node.request_status(art._body(proj), **kw)

                    job = {
                        "id": "job_1",
                        "created": "2026-12-16T12:10:00",
                        "revision": 1,
                        "profile_sha256": proj_fps["profile_sha256"],
                        "owner_token": "tok",
                        "selection": {"kind": "all"},
                        "plan": plan_fps,
                    }
                    finalized = art.finalize(proj_fps, job, _FakeNative())
                by_kind = {item["kind"]: item for item in finalized}
                self.assertIn("full_video", by_kind)
                mult = out_fps // 24
                self.assertEqual(by_kind["full_video"]["frames"], 43 * mult)
                self.assertEqual(by_kind["full_video"]["fps"], out_fps)


if __name__ == "__main__":
    unittest.main()
