"""Tests for clip-edits-1 data model, exact 17f zero-VAE patch math, visible_frames, B2 Continue, and B3 layout_key."""

import copy
import json
import unittest

from h3_continuity import patches, timeline as rules, tracks


def _doc(boxes, **extra):
    return json.dumps({"version": 1, "prompt": "", "boxes": boxes, **extra})


class PatchesAndWindowTests(unittest.TestCase):
    def test_fresh_clip_interior_exact_zero_vae_reencode(self):
        # 124f fresh clip (context=0), mark [42, 82) -> snaps to edit [39, 85), prefix [0, 39), suffix [85, 124)
        w = patches.compute_window(124, 0, 42, 82, "keep_ending", max_frames=362, carry_budget=39)
        self.assertEqual((w.prefix_start_l, w.edit_start_l, w.edit_end_l, w.suffix_end_l), (0, 39, 85, 124))
        self.assertEqual(w.total_l, 124)
        self.assertEqual(w.context_frames, 0)
        self.assertEqual(w.prefix_start_l % 17, 0)
        self.assertEqual(w.edit_end_l % 17, 0)
        self.assertTrue(w.has_prefix_pin)
        self.assertTrue(w.has_suffix_pin)
        self.assertTrue(w.is_full_clip)
        self.assertEqual((w.output_start_l, w.output_end_l), (0, 124))
        self.assertEqual((w.snapped_start, w.snapped_end), (39, 85))
        self.assertEqual((w.ref_start_l, w.ref_frames), (34, 56))
        self.assertEqual(w.ref_start_l % 17, 0)
        self.assertEqual((w.ref_frames - 5) % 17, 0)
        self.assertLessEqual(w.ref_start_l, w.edit_start_l)
        self.assertGreaterEqual(w.ref_start_l + w.ref_frames, w.edit_end_l)
        self.assertLessEqual(w.ref_start_l + w.ref_frames, w.total_l)

    def test_review_focus_1_continuing_clip_frame_zero_keeps_zero_vae_prefix(self):
        # Continuing clip: 119f generated + 39f carried = 158f saved run; mark clip-local [0, 20)
        w = patches.compute_window(119, 39, 0, 20, "keep_ending", max_frames=362, carry_budget=39)
        self.assertTrue(w.has_prefix_pin)
        self.assertTrue(w.has_suffix_pin)
        self.assertEqual((w.prefix_start_l, w.edit_start_l, w.edit_end_l), (0, 39, 68))
        self.assertEqual(w.suffix_end_l, 107)
        self.assertEqual(w.total_l, 158)
        self.assertEqual(w.context_frames, 39)
        self.assertEqual(w.prefix_start_l % 17, 0)
        self.assertEqual(w.edit_end_l % 17, 0)
        self.assertEqual((w.snapped_start, w.snapped_end), (0, 29))
        self.assertTrue(w.is_full_clip)
        self.assertEqual((w.output_start_l, w.output_end_l), (0, 158))
        self.assertEqual(w.ref_start_l % 17, 0)
        self.assertEqual((w.ref_frames - 5) % 17, 0)
        self.assertLessEqual(w.ref_start_l, w.edit_start_l)
        self.assertGreaterEqual(w.ref_start_l + w.ref_frames, w.edit_end_l)

    def test_fresh_clip_near_start_drops_prefix_and_aligns_suffix_mod_17(self):
        w = patches.compute_window(124, 0, 0, 20, "keep_ending", max_frames=362, carry_budget=39)
        self.assertFalse(w.has_prefix_pin)
        self.assertTrue(w.has_suffix_pin)
        self.assertEqual((w.prefix_start_l, w.edit_start_l, w.edit_end_l), (0, 0, 34))
        self.assertEqual(w.edit_end_l % 17, 0)
        self.assertEqual((w.suffix_end_l - w.prefix_start_l - 5) % 17, 0)
        self.assertEqual((w.snapped_start, w.snapped_end), (0, 34))
        self.assertEqual((w.ref_start_l, w.ref_frames), (0, 39))

    def test_near_end_drops_suffix_pin(self):
        w = patches.compute_window(124, 0, 100, 121, "keep_ending", max_frames=362, carry_budget=39)
        self.assertTrue(w.has_prefix_pin)
        self.assertFalse(w.has_suffix_pin)
        self.assertEqual(w.edit_end_l, 124)
        self.assertEqual(w.suffix_end_l, 124)
        self.assertEqual(w.prefix_start_l % 17, 0)
        self.assertEqual((w.ref_frames - 5) % 17, 0)
        self.assertEqual(w.ref_start_l + w.ref_frames, 124)

    def test_continue_to_end_and_windowed_over_362f(self):
        w = patches.compute_window(124, 0, 42, 82, "continue_to_end")
        self.assertTrue(w.has_prefix_pin)
        self.assertFalse(w.has_suffix_pin)
        self.assertEqual(w.edit_start_l, 39)
        self.assertEqual(w.edit_end_l, 124)
        self.assertEqual(w.suffix_end_l, 124)
        self.assertEqual((w.ref_start_l, w.ref_frames), (34, 90))
        self.assertEqual((w.ref_frames - 5) % 17, 0)

        w_long = patches.compute_window(498, 0, 200, 240, "keep_ending", max_frames=362, carry_budget=39)
        self.assertFalse(w_long.is_full_clip)
        self.assertEqual((w_long.output_start_l, w_long.output_end_l), (w_long.prefix_start_l, w_long.suffix_end_l))
        self.assertEqual(w_long.output_start_l % 17, 0)
        self.assertEqual((w_long.output_end_l - w_long.output_start_l - 5) % 17, 0)
        self.assertLessEqual(w_long.output_end_l - w_long.output_start_l, 362)
        self.assertEqual((w_long.ref_frames - 5) % 17, 0)

    def test_windowed_span_shrinks_carry_or_rejects_over_max_frames(self):
        # 498f fresh clip, [100, 410) -> edit [90, 425) = 335f; with 39f pins = 413 > 362, shrinking pins to 5f+5f = 345 <= 362
        w_fit = patches.compute_window(498, 0, 100, 410, "keep_ending", max_frames=362, carry_budget=39)
        self.assertFalse(w_fit.is_full_clip)
        self.assertLessEqual(w_fit.output_end_l - w_fit.output_start_l, 362)
        self.assertEqual(w_fit.prefix_start_l % 17, 0)
        self.assertEqual((w_fit.output_end_l - w_fit.output_start_l - 5) % 17, 0)

        # Span genuinely exceeding max_frames even with minimal pins raises ValueError
        with self.assertRaises(ValueError):
            patches.compute_window(498, 0, 20, 460, "keep_ending", max_frames=362, carry_budget=39)

    def test_compute_window_invalid_arguments(self):
        with self.assertRaises(ValueError):
            patches.compute_window(124, 0, -1, 20, "keep_ending")
        with self.assertRaises(ValueError):
            patches.compute_window(124, 0, 20, 20, "keep_ending")
        with self.assertRaises(ValueError):
            patches.compute_window(124, 0, 20, 125, "keep_ending")
        with self.assertRaises(ValueError):
            patches.compute_window(124, 0, 20, 40, "bad_mode")

    def test_parse_patches_drops_active_take_normalizes_audio_and_validates_bounds(self):
        parsed = patches.parse_patches({
            "frames": 124,
            "patches": [
                {
                    "id": "p1",
                    "kind": "ai_chunk",
                    "in_frame": 39,
                    "out_frame": 85,
                    "exit_mode": "keep_ending",
                    "audio_mode": "preserve_source",
                    "active_take": "2026-11-29T20:41:09",
                    "fade_in": 0,
                    "fade_out": 4,
                    "prompt": "Keep @chunk; red sweater.",
                },
                {
                    "id": "p2",
                    "kind": "take",
                    "in_frame": 10,
                    "out_frame": 38,
                    "source_take": "2026-11-29T20:41:09",
                    "fade_in": 2,
                    "fade_out": 2,
                },
            ],
        })
        self.assertEqual(len(parsed), 2)
        self.assertNotIn("active_take", parsed[0])
        self.assertEqual(parsed[0]["audio_mode"], "keep_original")
        self.assertEqual(parsed[0]["fade_out"], 4)
        self.assertEqual(parsed[0]["ref_mode"], "video_ref")
        self.assertFalse(parsed[0]["bypass"])
        self.assertEqual(parsed[1]["kind"], "take")
        self.assertEqual(parsed[1]["source_take"], "2026-11-29T20:41:09")
        self.assertEqual(parsed[1]["audio_mode"], "regenerate")

        # Out-of-bounds, bad fade, duplicate id, missing source_take on kind="take"
        for bad in (
            [{"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": 125}],
            [{"id": "p1", "kind": "ai_chunk", "in_frame": 40, "out_frame": 40}],
            [{"id": "p1", "kind": "ai_chunk", "in_frame": -1, "out_frame": 20}],
            [{"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 30, "fade_out": 13}],
            [{"id": "p1", "kind": "unknown", "in_frame": 10, "out_frame": 30}],
            [{"id": "p1", "kind": "take", "in_frame": 10, "out_frame": 30}],
            [
                {"id": "dup", "kind": "ai_chunk", "in_frame": 0, "out_frame": 20},
                {"id": "dup", "kind": "ai_chunk", "in_frame": 20, "out_frame": 40},
            ],
        ):
            with self.assertRaises(ValueError):
                patches.parse_patches({"frames": 124, "patches": bad})

    def test_non_overlapping_invariant_and_stale_ai_patch(self):
        # Overlapping bypassed patch allowed; touching active patches allowed
        patches.validate_non_overlapping([
            {"id": "p1", "in_frame": 10, "out_frame": 40, "bypass": False},
            {"id": "p2", "in_frame": 20, "out_frame": 50, "bypass": True},
            {"id": "p3", "in_frame": 40, "out_frame": 60, "bypass": False},
        ])
        with self.assertRaises(ValueError):
            patches.validate_non_overlapping([
                {"id": "p1", "in_frame": 10, "out_frame": 40, "bypass": False},
                {"id": "p2", "in_frame": 39, "out_frame": 60, "bypass": False},
            ])

        self.assertTrue(patches.is_stale_ai_patch({"kind": "ai_chunk"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "ai_chunk"}, {"base_take": "T2"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "ai_chunk"}, None, "T2"))
        self.assertTrue(patches.is_stale_ai_patch({"kind": "keyframe_chunk"}, {"base_take": "T1"}, "T2"))
        self.assertTrue(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "ai_audio_only"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "take"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "mute"}, None, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "duck", "gain_db": -12.0}, None, "T2"))

    def test_check_flatten_eligibility(self):
        base_manifest = {
            "segments": [{"index": 1, "stem": "seg_0001", "created": "T1", "frames": 124, "context_frames": 0, "timeline": {"box": "b1"}}],
            "patches": [{"patch": "p1", "stem": "patch@p1", "base_take": "T1", "frames": 124, "context_frames": 0}],
        }
        # Single full-clip unfaded ai_chunk -> instant
        tl_instant = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 39, "out_frame": 85, "fade_in": 0, "fade_out": 0}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res = patches.check_flatten_eligibility(tl_instant, 0, "", base_manifest)
        self.assertEqual(res.mode, "instant")
        self.assertFalse(res.needs_audio_vae)

        # Non-zero fade with keep_original -> gpu, needs_audio_vae=False
        tl_fade = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 39, "out_frame": 85, "fade_in": 0, "fade_out": 4, "audio_mode": "keep_original"}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_fade = patches.check_flatten_eligibility(tl_fade, 0, "", base_manifest)
        self.assertEqual(res_fade.mode, "gpu")
        self.assertFalse(res_fade.needs_audio_vae)

        # Active CPU duck -> gpu, needs_audio_vae=True
        tl_duck = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p_duck", "kind": "audio_patch", "in_frame": 10, "out_frame": 30, "audio_mode": "duck", "gain_db": -12.0}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_duck = patches.check_flatten_eligibility(tl_duck, 0, "", base_manifest)
        self.assertEqual(res_duck.mode, "gpu")
        self.assertTrue(res_duck.needs_audio_vae)

        # Freeze clip -> gpu
        tl_freeze = rules.parse(_doc([{
            "id": "b1", "frames": 24, "exact": True, "prompt": "Hold.",
            "freeze": {"source_take": "T1", "source_frame": 12, "frames": 24},
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_freeze = patches.check_flatten_eligibility(tl_freeze, 0, "", base_manifest)
        self.assertEqual(res_freeze.mode, "gpu")
        self.assertTrue(res_freeze.needs_audio_vae)

        # Legacy layers -> gpu
        tl_layers = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "layers": [{"id": "v2", "prompt": "Alt."}],
            "switch": {"fade": 0, "cuts": [{"at": 51, "to": "v2"}], "sound": "screen"},
        }], requires=["video-layers-1"]))
        res_layers = patches.check_flatten_eligibility(tl_layers, 0, "", base_manifest)
        self.assertEqual(res_layers.mode, "gpu")

        # On-grid take comp [17, 51) -> instant; off-grid take comp [10, 38) -> gpu
        tl_take_ok = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p_t", "kind": "take", "in_frame": 17, "out_frame": 51, "source_take": "T0", "fade_in": 0, "fade_out": 0}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(patches.check_flatten_eligibility(tl_take_ok, 0, "", base_manifest).mode, "instant")

        tl_take_off = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p_t", "kind": "take", "in_frame": 10, "out_frame": 38, "source_take": "T0", "fade_in": 0, "fade_out": 0}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(patches.check_flatten_eligibility(tl_take_off, 0, "", base_manifest).mode, "gpu")

        # Off-grid trim_out -> gpu; on-grid trim_out (90 = 17*5+5) -> instant
        tl_trim_off = rules.parse(_doc([{"id": "b1", "frames": 124, "trim_out": 96, "prompt": "Scene."}]))
        self.assertEqual(patches.check_flatten_eligibility(tl_trim_off, 0, "", base_manifest).mode, "gpu")
        tl_trim_on = rules.parse(_doc([{"id": "b1", "frames": 124, "trim_out": 90, "prompt": "Scene."}]))
        self.assertEqual(patches.check_flatten_eligibility(tl_trim_on, 0, "", base_manifest).mode, "instant")

        # Stale faded AI patch is auto-bypassed and does not force GPU flatten
        stale_manifest = copy.deepcopy(base_manifest)
        stale_manifest["segments"][0]["created"] = "T2"
        self.assertEqual(patches.check_flatten_eligibility(tl_fade, 0, "", stale_manifest).mode, "instant")


class ClipEditsTimelineTests(unittest.TestCase):
    def test_clip_edits_feature_in_requires_and_parallel_fields_parsed(self):
        self.assertEqual(rules.CLIP_EDITS_FEATURE, "clip-edits-1")
        self.assertIn("clip-edits-1", rules.REQUIRES)
        parsed = rules.parse(_doc(
            [
                {
                    "id": "b_left",
                    "frames": 192,
                    "exact": True,
                    "cut": True,
                    "prompt": "Left half.",
                    "trim_in": 0,
                    "trim_out": 96,
                    "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 20, "out_frame": 60}],
                },
                {
                    "id": "b_right",
                    "frames": 192,
                    "exact": True,
                    "cut": True,
                    "prompt": "Right half.",
                    "trim_in": 96,
                    "trim_out": 192,
                    "source_take": "2026-11-29T21:14:05",
                    "source_box": "b_left",
                },
                {
                    "id": "b_freeze",
                    "frames": 24,
                    "exact": True,
                    "cut": True,
                    "prompt": "Hold.",
                    "freeze": {"source_take": "2026-11-29T21:14:05", "source_frame": 95, "frames": 24},
                },
            ],
            requires=["clip-edits-1"],
            markers=[{"id": "m_1", "frame": 120, "label": "Dialogue beat", "color": "#4EA1F3"}],
        ))
        self.assertEqual(parsed.trim_in, [0, 96, 0])
        self.assertEqual(parsed.trim_out, [96, 192, None])
        self.assertEqual(parsed.source_take, [None, "2026-11-29T21:14:05", None])
        self.assertEqual(parsed.source_box, [None, "b_left", None])
        self.assertEqual(parsed.freeze[2], {"source_take": "2026-11-29T21:14:05", "source_frame": 95, "frames": 24})
        self.assertEqual(len(parsed.patches[0]), 1)
        self.assertEqual(parsed.patches[1], [])
        self.assertEqual(parsed.markers, [{"id": "m_1", "frame": 120, "label": "Dialogue beat", "color": "#4EA1F3"}])
        # Visible frames vs played_frames
        self.assertEqual(rules.played_frames(parsed, 0), 192)
        self.assertEqual(rules.visible_frames(parsed, 0), 96)
        self.assertEqual(rules.visible_frames(parsed, 1), 96)
        self.assertEqual(rules.visible_frames(parsed, 2), 24)
        # Parallel fields are NOT on Box
        for attr in ("trim_in", "trim_out", "source_take", "source_box", "freeze", "patches"):
            self.assertFalse(hasattr(parsed.boxes[0], attr))

    def test_tracks_razor_split_placements_use_visible_frames(self):
        # Razor split of a 192f clip at frame 96 in tracks mode must NOT trigger a same-track overlap error
        parsed = rules.parse(_doc(
            [
                {"id": "A", "track": "v1", "start": 0, "frames": 192, "exact": True, "cut": True, "trim_in": 0, "trim_out": 96, "prompt": "One."},
                {"id": "B", "track": "v1", "start": 96, "frames": 192, "exact": True, "cut": True, "trim_in": 96, "trim_out": 192, "source_take": "T1", "source_box": "A", "prompt": "One."},
            ],
            requires=[tracks.FEATURE, rules.CLIP_EDITS_FEATURE],
            tracks=[{"id": "v1", "type": "video", "name": "Video 1"}],
        ))
        self.assertEqual(parsed.placements["A"]["end"], 96)
        self.assertEqual(parsed.placements["B"]["start"], 96)
        self.assertEqual(parsed.placements["B"]["end"], 192)

    def test_b2_allows_continue_after_trim_out_or_patches(self):
        # Exact clip with trim_out followed by Continue (cut=False) is allowed by parse() and box_length()
        tl_trimmed = rules.parse(_doc([
            {"id": "a", "frames": 96, "exact": True, "cut": True, "trim_out": 73, "prompt": "One."},
            {"id": "b", "frames": 51, "cut": False, "prompt": "Two."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(rules.box_length(tl_trimmed, 1, 39), (51, 39))

        # Exact clip with patches[] followed by Continue (cut=False) is allowed by parse() and box_length()
        tl_patched = rules.parse(_doc([
            {"id": "a", "frames": 96, "exact": True, "cut": True, "prompt": "One.",
             "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 39, "out_frame": 85}]},
            {"id": "b", "frames": 51, "cut": False, "prompt": "Two."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(rules.box_length(tl_patched, 1, 39), (51, 39))

        # Exact clip WITHOUT trim_out or patches still raises _drop_conflict
        tl_plain = rules.parse(_doc([
            {"id": "a", "frames": 96, "exact": True, "cut": True, "prompt": "One."},
            {"id": "b", "frames": 51, "cut": False, "prompt": "Two."},
        ]))
        with self.assertRaisesRegex(ValueError, "make box 2 a cut"):
            rules.box_length(tl_plain, 1, 39)

    def test_layout_key_ignores_trims_patches_and_raw_track_start_unless_locked_cues_shift(self):
        base_doc = {
            "version": 1,
            "prompt": "",
            "requires": [tracks.FEATURE, rules.CLIP_EDITS_FEATURE],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "A", "track": "v1", "start": 0, "frames": 124, "cut": True, "seed": 7, "prompt": "A kitchen."},
            ],
        }
        base_tl = rules.parse(json.dumps(base_doc))
        base_key = rules.layout_key(base_tl, 0)

        # Adding trims, source_take, patches, markers, and moving raw start keeps layout_key identical
        edited = copy.deepcopy(base_doc)
        edited["markers"] = [{"id": "m1", "frame": 24, "label": "Beat", "color": "#4EA1F3"}]
        edited["boxes"][0].update(
            start=48,
            trim_in=24,
            trim_out=96,
            source_take="T1",
            source_box="A0",
            patches=[{"id": "p1", "kind": "ai_chunk", "in_frame": 39, "out_frame": 85}],
        )
        self.assertEqual(rules.layout_key(rules.parse(json.dumps(edited)), 0), base_key)

        # With a locked audio_clip overlapping A: moving raw start invalidates layout_key,
        # while NLE left-trim (advancing start by delta trim_in) preserves layout_key!
        with_audio = copy.deepcopy(base_doc)
        with_audio["tracks"].append({"id": "a1", "type": "audio", "name": "Audio 1"})
        with_audio["audio_clips"] = [{
            "slot": "audio1", "track": "a1", "start": 0.0, "source_start": 0.0, "duration": 6.0,
            "file": {"type": "input", "filename": "music.wav", "subfolder": ""}, "locked": True,
        }]
        audio_key = rules.layout_key(rules.parse(json.dumps(with_audio)), 0)

        moved_audio = copy.deepcopy(with_audio)
        moved_audio["boxes"][0]["start"] = 24
        self.assertNotEqual(rules.layout_key(rules.parse(json.dumps(moved_audio)), 0), audio_key)

        left_trimmed_audio = copy.deepcopy(with_audio)
        left_trimmed_audio["boxes"][0]["start"] = 24
        left_trimmed_audio["boxes"][0]["trim_in"] = 24
        self.assertEqual(rules.layout_key(rules.parse(json.dumps(left_trimmed_audio)), 0), audio_key)

        # With timed_text overlapping A: moving raw start invalidates layout_key
        with_text = copy.deepcopy(base_doc)
        with_text["timed_text"] = {
            "version": 1,
            "source_name": "lyrics.srt",
            "source_sha256": "0" * 64,
            "direction": "Clean white subtitle.",
            "enabled": True,
            "sync_audio": False,
            "audio_slot": "audio1",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 6.0,
            "cues": [{"id": "c1", "text": "HELLO", "start": 1.0, "end": 2.0}],
        }
        text_key = rules.layout_key(rules.parse(json.dumps(with_text)), 0)
        moved_text = copy.deepcopy(with_text)
        moved_text["boxes"][0]["start"] = 24
        self.assertNotEqual(rules.layout_key(rules.parse(json.dumps(moved_text)), 0), text_key)
        left_trimmed_text = copy.deepcopy(with_text)
        left_trimmed_text["boxes"][0]["start"] = 24
        left_trimmed_text["boxes"][0]["trim_in"] = 24
        self.assertEqual(rules.layout_key(rules.parse(json.dumps(left_trimmed_text)), 0), text_key)

        # With video_slices active on A (@video1): moving raw start invalidates layout_key;
        # when A does NOT mention @video1, moving raw start keeps layout_key unchanged
        with_vs = copy.deepcopy(base_doc)
        with_vs["video_slices"] = ["video1"]
        with_vs["boxes"][0]["prompt"] = "Match @video1 motion."
        vs_key = rules.layout_key(rules.parse(json.dumps(with_vs)), 0)
        moved_vs = copy.deepcopy(with_vs)
        moved_vs["boxes"][0]["start"] = 24
        self.assertNotEqual(rules.layout_key(rules.parse(json.dumps(moved_vs)), 0), vs_key)

        unused_vs = copy.deepcopy(base_doc)
        unused_vs["video_slices"] = ["video1"]
        unused_vs_key = rules.layout_key(rules.parse(json.dumps(unused_vs)), 0)
        moved_unused_vs = copy.deepcopy(unused_vs)
        moved_unused_vs["boxes"][0]["start"] = 24
        self.assertEqual(rules.layout_key(rules.parse(json.dumps(moved_unused_vs)), 0), unused_vs_key)

    def test_sequential_mode_trim_preserves_later_layout_key_unless_locked_audio_shifts(self):
        seq = [
            {"id": "a", "frames": 124, "cut": True, "seed": 1, "prompt": "One."},
            {"id": "b", "frames": 107, "cut": True, "seed": 2, "prompt": "Two."},
        ]
        plain = rules.parse(_doc(seq))
        trimmed = rules.parse(_doc([{**seq[0], "trim_out": 96}, seq[1]], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(rules.layout_key(plain, 1), rules.layout_key(trimmed, 1))

        # When box b overlaps a locked audio clip, trimming box a shifts box b relative to audio -> invalidates b
        audio = [{
            "slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 10.0,
            "file": {"type": "input", "filename": "music.wav", "subfolder": ""}, "locked": True,
        }]
        plain_audio = rules.parse(_doc(seq, audio_clips=audio))
        trimmed_audio = rules.parse(_doc([{**seq[0], "trim_out": 96}, seq[1]], audio_clips=audio, requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(rules.layout_key(plain_audio, 0), rules.layout_key(trimmed_audio, 0))
        self.assertNotEqual(rules.layout_key(plain_audio, 1), rules.layout_key(trimmed_audio, 1))

    def test_parse_rejects_invalid_trims_overlapping_patches_freeze_and_markers(self):
        # Overlapping active patches rejected on parse()
        with self.assertRaises(ValueError):
            rules.parse(_doc([{
                "id": "a", "frames": 124, "prompt": "One.",
                "patches": [
                    {"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 40, "bypass": False},
                    {"id": "p2", "kind": "ai_chunk", "in_frame": 39, "out_frame": 60, "bypass": False},
                ],
            }]))
        # trim_in >= trim_out or trim_out > played_frames rejected
        for bad_box in (
            {"id": "a", "frames": 124, "prompt": "One.", "trim_in": -1},
            {"id": "a", "frames": 124, "prompt": "One.", "trim_in": 50, "trim_out": 50},
            {"id": "a", "frames": 124, "prompt": "One.", "trim_out": 125},
            {"id": "a", "frames": 124, "prompt": "One.", "trim_in": 124},
            {"id": "a", "frames": 124, "prompt": "One.", "freeze": {"source_take": "", "source_frame": 0}},
            {"id": "a", "frames": 124, "prompt": "One.", "source_take": ""},
        ):
            with self.assertRaises(ValueError):
                rules.parse(_doc([bad_box]))
        # Duplicate marker IDs or negative frame rejected
        for bad_markers in (
            [{"id": "m1", "frame": -1}],
            [{"id": "m1", "frame": 10}, {"id": "m1", "frame": 20}],
        ):
            with self.assertRaises(ValueError):
                rules.parse(_doc([{"id": "a", "frames": 124, "prompt": "One."}], markers=bad_markers))


if __name__ == "__main__":
    unittest.main()
