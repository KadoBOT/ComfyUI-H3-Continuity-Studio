"""Tests for clip-edits-1 data model, exact 17f zero-VAE patch math, visible_frames, B2 Continue, and B3 layout_key."""

import copy
import json
import os
import tempfile
import unittest

import torch
from safetensors.torch import save_file

from h3_continuity import audio_tracks, dialogue, patches, timeline as rules, tracks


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

        # Per-channel classification & non-overlap: video-only + audio-only coexist; same-channel overlaps fail
        self.assertEqual(patches.patch_channels({"kind": "ai_chunk"}), frozenset({"video"}))
        self.assertEqual(patches.patch_channels({"kind": "ai_chunk", "audio_mode": "preserve_source"}), frozenset({"video"}))
        self.assertEqual(patches.patch_channels({"kind": "ai_chunk", "audio_mode": "regenerate"}), frozenset({"video", "audio"}))
        self.assertEqual(patches.patch_channels({"kind": "keyframe_chunk"}), frozenset({"video"}))
        self.assertEqual(patches.patch_channels({"kind": "take"}), frozenset({"video", "audio"}))
        self.assertEqual(patches.patch_channels({"kind": "take", "audio_mode": "keep_original"}), frozenset({"video"}))
        self.assertEqual(patches.patch_channels({"kind": "audio_patch", "audio_mode": "mute"}), frozenset({"audio"}))
        self.assertEqual(patches.patch_channels({"kind": "audio_patch", "audio_mode": "ai_audio_only"}), frozenset({"audio"}))

        patches.validate_non_overlapping([
            {"id": "p_vis", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "audio_mode": "keep_original", "bypass": False},
            {"id": "p_aud", "kind": "audio_patch", "in_frame": 10, "out_frame": 50, "audio_mode": "mute", "bypass": False},
        ])
        patches.validate_non_overlapping([
            {"id": "p_kf", "kind": "keyframe_chunk", "in_frame": 10, "out_frame": 50, "audio_mode": "keep_original", "bypass": False},
            {"id": "p_duck", "kind": "audio_patch", "in_frame": 20, "out_frame": 40, "audio_mode": "duck", "bypass": False},
        ])
        patches.validate_non_overlapping([
            {"id": "p_take", "kind": "take", "in_frame": 10, "out_frame": 50, "audio_mode": "keep_original", "bypass": False},
            {"id": "p_aud", "kind": "audio_patch", "in_frame": 10, "out_frame": 50, "audio_mode": "ai_audio_only", "bypass": False},
        ])

        with self.assertRaisesRegex(ValueError, "audio channel"):
            patches.validate_non_overlapping([
                {"id": "p_vis", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "audio_mode": "regenerate", "bypass": False},
                {"id": "p_aud", "kind": "audio_patch", "in_frame": 20, "out_frame": 40, "audio_mode": "mute", "bypass": False},
            ])
        with self.assertRaisesRegex(ValueError, "audio channel"):
            patches.validate_non_overlapping([
                {"id": "p_take", "kind": "take", "in_frame": 10, "out_frame": 50, "bypass": False},
                {"id": "p_aud", "kind": "audio_patch", "in_frame": 20, "out_frame": 40, "audio_mode": "duck", "bypass": False},
            ])
        with self.assertRaisesRegex(ValueError, "audio channel"):
            patches.validate_non_overlapping([
                {"id": "a1", "kind": "audio_patch", "in_frame": 10, "out_frame": 40, "audio_mode": "mute", "bypass": False},
                {"id": "a2", "kind": "audio_patch", "in_frame": 30, "out_frame": 60, "audio_mode": "duck", "bypass": False},
            ])
        with self.assertRaisesRegex(ValueError, "video channel"):
            patches.validate_non_overlapping([
                {"id": "v1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 40, "bypass": False},
                {"id": "v2", "kind": "keyframe_chunk", "in_frame": 30, "out_frame": 60, "bypass": False},
            ])

        # timeline.parse accepts overlapping active visual (keep_original) + audio_patch
        tl_coexist = rules.parse(_doc([{
            "id": "b1",
            "frames": 124,
            "prompt": "Scene.",
            "patches": [
                {"id": "p_vis", "kind": "ai_chunk", "in_frame": 20, "out_frame": 60, "audio_mode": "keep_original"},
                {"id": "p_aud", "kind": "audio_patch", "in_frame": 20, "out_frame": 60, "audio_mode": "duck", "gain_db": -12.0},
            ],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(len(tl_coexist.patches[0]), 2)

        # timeline.parse rejects overlapping regenerate visual + audio_patch
        with self.assertRaisesRegex(ValueError, "audio channel"):
            rules.parse(_doc([{
                "id": "b1",
                "frames": 124,
                "prompt": "Scene.",
                "patches": [
                    {"id": "p_vis", "kind": "ai_chunk", "in_frame": 20, "out_frame": 60, "audio_mode": "regenerate"},
                    {"id": "p_aud", "kind": "audio_patch", "in_frame": 30, "out_frame": 50, "audio_mode": "mute"},
                ],
            }], requires=[rules.CLIP_EDITS_FEATURE]))

        # Overlapping active spatial-mask video patches are allowed when both define spatial_mask
        mask_a = {"file": {"filename": "mask_a.png", "subfolder": "h3_previews", "type": "output"}, "feather_px": 0, "invert": False}
        mask_b = {"file": {"filename": "mask_b.png", "subfolder": "h3_previews", "type": "output"}, "feather_px": 8, "invert": False}
        patches.validate_non_overlapping([
            {"id": "m1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "bypass": False, "spatial_mask": mask_a},
            {"id": "m2", "kind": "keyframe_chunk", "in_frame": 20, "out_frame": 60, "bypass": False, "spatial_mask": mask_b},
        ])

        # Overlapping full-frame video patch + masked patch is rejected in either order (including after nested masked patches)
        with self.assertRaisesRegex(ValueError, "video channel"):
            patches.validate_non_overlapping([
                {"id": "full", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "bypass": False, "spatial_mask": None},
                {"id": "m1", "kind": "ai_chunk", "in_frame": 20, "out_frame": 40, "bypass": False, "spatial_mask": mask_a},
            ])
        with self.assertRaisesRegex(ValueError, "video channel"):
            patches.validate_non_overlapping([
                {"id": "m_outer", "kind": "ai_chunk", "in_frame": 0, "out_frame": 60, "bypass": False, "spatial_mask": mask_a},
                {"id": "m_inner", "kind": "ai_chunk", "in_frame": 10, "out_frame": 25, "bypass": False, "spatial_mask": mask_b},
                {"id": "full_late", "kind": "ai_chunk", "in_frame": 40, "out_frame": 70, "bypass": False, "spatial_mask": None},
            ])

        # Overlapping masked patches that both write audio (audio_mode='regenerate') still conflict on audio channel
        with self.assertRaisesRegex(ValueError, "audio channel"):
            patches.validate_non_overlapping([
                {"id": "m1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "audio_mode": "regenerate", "bypass": False, "spatial_mask": mask_a},
                {"id": "m2", "kind": "ai_chunk", "in_frame": 20, "out_frame": 60, "audio_mode": "regenerate", "bypass": False, "spatial_mask": mask_b},
            ])

        # timeline.parse accepts overlapping active spatial_mask patches and rejects overlapping full-frame + masked
        tl_masked = rules.parse(_doc([{
            "id": "b1",
            "frames": 124,
            "prompt": "Scene.",
            "patches": [
                {"id": "m1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "audio_mode": "keep_original", "spatial_mask": mask_a},
                {"id": "m2", "kind": "ai_chunk", "in_frame": 20, "out_frame": 60, "audio_mode": "keep_original", "spatial_mask": mask_b},
            ],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual([p["id"] for p in tl_masked.patches[0]], ["m1", "m2"])

        with self.assertRaisesRegex(ValueError, "video channel"):
            rules.parse(_doc([{
                "id": "b1",
                "frames": 124,
                "prompt": "Scene.",
                "patches": [
                    {"id": "m1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "audio_mode": "keep_original", "spatial_mask": mask_a},
                    {"id": "full", "kind": "ai_chunk", "in_frame": 20, "out_frame": 60, "audio_mode": "keep_original"},
                ],
            }], requires=[rules.CLIP_EDITS_FEATURE]))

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

    def test_flatten_eligibility_retimed_continuity_and_unrendered_patch_order(self):
        from unittest import mock
        from h3_continuity import flatten, timeline_node
        from h3_continuity.timeline_api import service as timeline_api_service

        # 1. Continuing retimed clip with 960 visible frames and 39 base context frames -> out_ctx=0,
        #    960 visible frames -> 974 grid frames <= 991 -> NOT blocked.
        tl_retimed_960 = rules.parse(_doc([
            {"id": "b0", "frames": 107, "cut": True, "prompt": "Prev."},
            {"id": "b1", "frames": 960, "cut": False, "exact": True, "reverse": True, "prompt": "Long reversed."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        manifest_960 = {
            "segments": [
                {"index": 1, "stem": "seg_0001", "created": "T0", "frames": 107, "context_frames": 0, "timeline": {"box": "b0"}},
                {"index": 2, "stem": "seg_0002", "created": "T1", "frames": 999, "context_frames": 39, "timeline": {"box": "b1"}},
            ],
            "patches": [],
        }
        elig_960 = patches.check_flatten_eligibility(tl_retimed_960, 1, "", manifest_960)
        self.assertEqual(elig_960.mode, "gpu")
        self.assertFalse(elig_960.blocked)
        self.assertIn("Retimed or reversed", elig_960.reason)

        # 2. Continuing retimed clip exceeding 991 visible grid frames (992 -> 1008) -> blocked with 991 error.
        tl_retimed_992 = rules.parse(_doc([
            {"id": "b0", "frames": 107, "cut": True, "prompt": "Prev."},
            {"id": "b1", "frames": 992, "cut": False, "exact": True, "reverse": True, "prompt": "Too long reversed."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        manifest_992 = copy.deepcopy(manifest_960)
        manifest_992["segments"][1]["frames"] = 1031
        elig_992 = patches.check_flatten_eligibility(tl_retimed_992, 1, "", manifest_992)
        self.assertEqual(elig_992.mode, "gpu")
        self.assertTrue(elig_992.blocked)
        self.assertIn("991", elig_992.reason)

        # 3. Retimed, frozen, and layered clips with an active unrendered AI patch -> blocked=True
        #    in both check_flatten_eligibility and POST /h3c/timeline/flatten (flatten.request).
        empty_patch_manifest = {
            "segments": [{"index": 1, "stem": "seg_0001", "created": "T1", "frames": 124, "context_frames": 0, "timeline": {"box": "b1"}}],
            "patches": [],
        }
        tl_retimed_unrendered = rules.parse(_doc([{
            "id": "b1", "frames": 124, "speed": 1.5, "prompt": "Retimed.",
            "patches": [{"id": "p_unr", "kind": "ai_chunk", "in_frame": 17, "out_frame": 51}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        tl_frozen_unrendered = rules.parse(_doc([{
            "id": "b1", "frames": 60, "exact": True, "prompt": "Frozen.",
            "freeze": {"source_take": "T1", "source_frame": 12, "frames": 60},
            "patches": [{"id": "p_unr", "kind": "ai_chunk", "in_frame": 17, "out_frame": 51}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        tl_layered_unrendered = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Layered.",
            "layers": [{"id": "v2", "prompt": "Alt."}],
            "switch": {"fade": 0, "cuts": [{"at": 51, "to": "v2"}], "sound": "screen"},
            "patches": [{"id": "p_unr", "kind": "ai_chunk", "in_frame": 17, "out_frame": 51}],
        }], requires=[rules.CLIP_EDITS_FEATURE, "video-layers-1"]))

        with tempfile.TemporaryDirectory() as tmp:
            for label, tl_case in (
                ("retimed", tl_retimed_unrendered),
                ("frozen", tl_frozen_unrendered),
                ("layered", tl_layered_unrendered),
            ):
                elig = patches.check_flatten_eligibility(tl_case, 0, "", empty_patch_manifest)
                self.assertEqual(elig.mode, "gpu", label)
                self.assertTrue(elig.blocked, label)
                self.assertIn("unrendered", elig.reason.lower(), label)

                with mock.patch.object(timeline_api_service, "authorize_sequence"), \
                     mock.patch.object(timeline_node, "read_request", return_value=(tl_case, tmp, {}, 39)), \
                     mock.patch.object(timeline_node, "saved_manifest", return_value=empty_patch_manifest):
                    dry_resp = flatten.request({"name": "seq_test", "box": "b1", "dry_run": True})
                    run_resp = flatten.request({"name": "seq_test", "box": "b1"})
                self.assertTrue(dry_resp["ok"], label)
                self.assertTrue(dry_resp["blocked"], label)
                self.assertEqual(dry_resp["mode"], "gpu", label)
                self.assertFalse(run_resp["ok"], label)
                self.assertTrue(run_resp["blocked"], label)
                self.assertIn("unrendered", run_resp["error"].lower(), label)

        # 4. Bypassing or rendering the AI patch on the retimed clip clears the block and restores GPU Flatten.
        tl_retimed_bypassed = rules.parse(_doc([{
            "id": "b1", "frames": 124, "speed": 1.5, "prompt": "Retimed.",
            "patches": [{"id": "p_unr", "kind": "ai_chunk", "in_frame": 17, "out_frame": 51, "bypass": True}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        elig_byp = patches.check_flatten_eligibility(tl_retimed_bypassed, 0, "", empty_patch_manifest)
        self.assertEqual(elig_byp.mode, "gpu")
        self.assertFalse(elig_byp.blocked)
        self.assertIn("Retimed or reversed", elig_byp.reason)

        rendered_patch_manifest = copy.deepcopy(empty_patch_manifest)
        rendered_patch_manifest["patches"] = [
            {"patch": "p_unr", "stem": "patch@p_unr", "base_take": "T1", "frames": 124, "context_frames": 0}
        ]
        elig_ren = patches.check_flatten_eligibility(tl_retimed_unrendered, 0, "", rendered_patch_manifest)
        self.assertEqual(elig_ren.mode, "gpu")
        self.assertFalse(elig_ren.blocked)
        self.assertIn("Retimed or reversed", elig_ren.reason)

    def test_flatten_eligibility_split_clip_archived_source_take_never_grabs_positional_segment(self):
        # Important #1: split box B has archived source_take="T1" (not in manifest["segments"]), while unrelated
        # segment C sits at index=2 (box_index + 1). Must NOT grab C's T3 and drop B's valid faded T1 patch!
        tl_split = rules.parse(_doc([
            {"id": "A", "frames": 124, "cut": True, "trim_out": 34, "prompt": "Left."},
            {
                "id": "B", "frames": 124, "cut": True, "trim_in": 34, "trim_out": 124,
                "source_take": "T1", "source_box": "A", "prompt": "Right.",
                "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 39, "out_frame": 85, "fade_out": 4}],
            },
            {"id": "C", "frames": 107, "cut": True, "prompt": "Third."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        manifest_with_c_at_pos2 = {
            "segments": [
                {"index": 1, "stem": "seg_0001", "created": "T2", "frames": 124, "context_frames": 0, "timeline": {"box": "A"}},
                {"index": 2, "stem": "seg_0002", "created": "T3", "frames": 107, "context_frames": 0, "timeline": {"box": "C"}},
            ],
            "patches": [{"patch": "p1", "stem": "patch@p1", "base_take": "T1", "frames": 124, "context_frames": 0}],
        }
        # trim_in=34 (0 mod 17), span=90 (17*5+5) is on-grid, so ONLY the valid faded T1 patch forces GPU!
        # With C (T3, ctx=0) at index=2, grabbing C would falsely mark T1 patch stale and return "instant".
        res_no_folder = patches.check_flatten_eligibility(tl_split, 1, "", manifest_with_c_at_pos2)
        self.assertEqual(res_no_folder.mode, "gpu")
        self.assertIn("fade", res_no_folder.reason.lower())

        # With real archived T1 in takes/ carrying context_frames=39, _find_base_entry resolves T1 from takes/
        with tempfile.TemporaryDirectory() as tmp:
            take_dir = os.path.join(tmp, "takes", "seg_0001_t1")
            os.makedirs(take_dir, exist_ok=True)
            t1_meta = {"index": 1, "stem": "seg_0001", "created": "T1", "frames": 158, "context_frames": 39, "timeline": {"box": "A"}}
            save_file({"video": torch.zeros((1, 1, 1, 1, 1))}, os.path.join(take_dir, "seg_0001.safetensors"),
                      metadata={"h3c": json.dumps(t1_meta)})
            # Box B with trim_in=12 on a ctx=39 continuing take: start_l = 39+12 = 51 (0 mod 17), span = 158-51 = 107 (17*6+5) -> instant!
            # Without resolving T1's context_frames=39 from takes/, start_l would be 0+12=12 (off-grid -> gpu)!
            tl_cont_split = rules.parse(_doc([
                {"id": "A", "frames": 119, "cut": True, "trim_out": 12, "prompt": "Left."},
                {"id": "B", "frames": 119, "cut": True, "trim_in": 12, "trim_out": 119, "source_take": "T1", "source_box": "A", "prompt": "Right."},
            ], requires=[rules.CLIP_EDITS_FEATURE]))
            res_from_takes = patches.check_flatten_eligibility(tl_cont_split, 1, tmp, manifest_with_c_at_pos2)
            self.assertEqual(res_from_takes.mode, "instant")

        # Non-split box B (source_take=None) must NOT match positional index=2 when that segment belongs to box "C"
        manifest_c_ctx39 = copy.deepcopy(manifest_with_c_at_pos2)
        manifest_c_ctx39["segments"][1]["context_frames"] = 39
        tl_non_split = rules.parse(_doc([
            {"id": "A", "frames": 124, "cut": True, "prompt": "First."},
            {"id": "B", "frames": 124, "cut": True, "prompt": "Second.",
             "patches": [{"id": "p_take", "kind": "take", "in_frame": 17, "out_frame": 51, "source_take": "T0"}]},
            {"id": "C", "frames": 107, "cut": True, "prompt": "Third."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        # Segment at index=2 belongs to "C" with context_frames=39; if wrongly picked for "B", 39+17=56%17!=0 -> gpu!
        res_non_split = patches.check_flatten_eligibility(tl_non_split, 1, "", manifest_c_ctx39)
        self.assertEqual(res_non_split.mode, "instant")

    def test_flatten_eligibility_long_timeline_max_frames_and_exact_clip_saved_length(self):
        # Important #2a: 498f clip on max_frames=498 timeline with unrendered/window-less ai_chunk [200, 240)
        # must compare against native MAX_FRAMES (362), NOT timeline.max_frames (498) -> gpu!
        tl_long = rules.parse(_doc([{
            "id": "b1", "frames": 498, "prompt": "Long scene.",
            "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 200, "out_frame": 240, "fade_in": 0, "fade_out": 0}],
        }], max_frames=498, requires=[rules.CLIP_EDITS_FEATURE]))
        manifest_long_no_patch = {
            "segments": [{"index": 1, "stem": "seg_0001", "created": "T1", "frames": 498, "context_frames": 0, "timeline": {"box": "b1"}}],
            "patches": [],
        }
        self.assertEqual(patches.check_flatten_eligibility(tl_long, 0, "", manifest_long_no_patch).mode, "gpu")

        # When manifest["patches"] explicitly confirms full-clip (frames >= 498 or is_full_clip=True) -> instant
        manifest_long_full = copy.deepcopy(manifest_long_no_patch)
        manifest_long_full["patches"] = [{"patch": "p1", "base_take": "T1", "frames": 498, "patch_window": {"is_full_clip": True}}]
        self.assertEqual(patches.check_flatten_eligibility(tl_long, 0, "", manifest_long_full).mode, "instant")

        # Important #2b: exact=True clip (frames=96 -> saved_total_l=107, dropped=11)
        tl_exact_ai = rules.parse(_doc([{
            "id": "b1", "frames": 96, "exact": True, "prompt": "Exact scene.",
            "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 39, "out_frame": 85, "fade_in": 0, "fade_out": 0}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        manifest_exact_short_patch = {
            "segments": [{"index": 1, "stem": "seg_0001", "created": "T1", "frames": 107, "played": 96, "context_frames": 0, "timeline": {"box": "b1"}}],
            "patches": [{"patch": "p1", "base_take": "T1", "frames": 96, "context_frames": 0}],
        }
        # Patch only has 96f (< saved_total_l=107) and [39, 85) is off-grid -> gpu!
        self.assertEqual(patches.check_flatten_eligibility(tl_exact_ai, 0, "", manifest_exact_short_patch).mode, "gpu")
        manifest_exact_full_patch = copy.deepcopy(manifest_exact_short_patch)
        manifest_exact_full_patch["patches"][0]["frames"] = 107
        self.assertEqual(patches.check_flatten_eligibility(tl_exact_ai, 0, "", manifest_exact_full_patch).mode, "instant")

        # exact=True clip (frames=96, saved_total_l=107) with take [17, 96): 96 != 107 and 96%17 != 0 -> gpu!
        tl_exact_take = rules.parse(_doc([{
            "id": "b1", "frames": 96, "exact": True, "prompt": "Exact scene.",
            "patches": [{"id": "p_t", "kind": "take", "in_frame": 17, "out_frame": 96, "source_take": "T0"}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(patches.check_flatten_eligibility(tl_exact_take, 0, "", manifest_exact_short_patch).mode, "gpu")

    def test_minor_guards_total_l_and_snapped_bounds(self):
        # Minor #1: total_l < GRID_BASE (5) rejected
        with self.assertRaises(ValueError):
            patches.compute_window(3, 0, 0, 3, "keep_ending")

        # Minor #2: snapped_start >= snapped_end or snapped_end > limit or snapped_start >= limit rejected
        for bad_patch in (
            {"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 40, "snapped_start": 40, "snapped_end": 40},
            {"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 40, "snapped_start": 50, "snapped_end": 30},
            {"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 40, "snapped_start": 0, "snapped_end": 125},
            {"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 40, "snapped_start": 124},
        ):
            with self.assertRaises(ValueError):
                patches.parse_patches({"frames": 124, "patches": [bad_patch]})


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
            markers=[
                {"id": "m_1", "frame": 120, "label": "Dialogue beat", "color": "#4EA1F3"},
                {"id": "m_2", "frame": 144, "label": "VFX cue", "color": "#E0605A", "notes": "  Check sparks  "},
                {"id": "m_3", "frame": 160, "label": "Empty note", "color": "#52C48A", "notes": "   "},
            ],
        ))
        self.assertEqual(parsed.trim_in, [0, 96, 0])
        self.assertEqual(parsed.trim_out, [96, 192, None])
        self.assertEqual(parsed.source_take, [None, "2026-11-29T21:14:05", None])
        self.assertEqual(parsed.source_box, [None, "b_left", None])
        self.assertEqual(parsed.freeze[2], {"source_take": "2026-11-29T21:14:05", "source_frame": 95, "frames": 24})
        self.assertEqual(len(parsed.patches[0]), 1)
        self.assertEqual(parsed.patches[1], [])
        self.assertEqual(
            parsed.markers,
            [
                {"id": "m_1", "frame": 120, "label": "Dialogue beat", "color": "#4EA1F3"},
                {"id": "m_2", "frame": 144, "label": "VFX cue", "color": "#E0605A", "notes": "Check sparks"},
                {"id": "m_3", "frame": 160, "label": "Empty note", "color": "#52C48A"},
            ],
        )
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
        # Duplicate marker IDs, negative frame, or non-string notes rejected
        for bad_markers in (
            [{"id": "m1", "frame": -1}],
            [{"id": "m1", "frame": 10}, {"id": "m1", "frame": 20}],
            [{"id": "m1", "frame": 10, "notes": 123}],
        ):
            with self.assertRaises(ValueError):
                rules.parse(_doc([{"id": "a", "frames": 124, "prompt": "One."}], markers=bad_markers))

    def test_tracks_left_trim_preserves_lettering_guide_dialogue_and_audio_tracks(self):
        # Important #3a: lettering preview guide + timed_text under tracks-mode NLE left-trim (start+=24, trim_in=24)
        base_text_doc = {
            "version": 1,
            "prompt": "",
            "requires": [tracks.FEATURE, rules.CLIP_EDITS_FEATURE],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "timed_text": {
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
            },
            "boxes": [
                {"id": "A", "track": "v1", "start": 0, "frames": 124, "cut": True, "seed": 7, "prompt": "A stage."},
            ],
        }
        tl_anchor = rules.parse(json.dumps(base_text_doc))
        anchor_meta = rules.frame_text(tl_anchor, 0, 36, 39)
        base_text_doc["boxes"][0]["previews"] = [{
            "shot": 1,
            "frame": 36,
            "guide": {
                "type": "output",
                "subfolder": "h3_previews",
                "filename": "shot1_guide.png",
                "visible_text": anchor_meta["visible_text"],
                "text_contract": anchor_meta["text_contract"],
            },
        }]
        tl_guide = rules.parse(json.dumps(base_text_doc))
        guide_key = rules.layout_key(tl_guide, 0)

        left_trimmed_guide = copy.deepcopy(base_text_doc)
        left_trimmed_guide["boxes"][0]["start"] = 24
        left_trimmed_guide["boxes"][0]["trim_in"] = 24
        tl_guide_trimmed = rules.parse(json.dumps(left_trimmed_guide))
        # Must NOT raise "box 1 guide timed text changed" and must keep layout_key identical!
        self.assertEqual(rules.layout_key(tl_guide_trimmed, 0), guide_key)

        # Important #3b: bound dialogue cue under tracks-mode NLE left-trim vs raw move
        wav = {"type": "input", "filename": "line.wav", "subfolder": ""}
        base_dlg_doc = {
            "version": 1,
            "prompt": "",
            "requires": [tracks.FEATURE, rules.CLIP_EDITS_FEATURE, "dialogue-cues-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "a1", "type": "audio", "name": "Audio 1"},
            ],
            "audio_clips": [
                {"slot": "audio1", "track": "a1", "start": 0.0, "source_start": 0.0, "duration": 10.0, "file": wav, "locked": True},
            ],
            "dialogue": {
                "version": 1,
                "cues": [{
                    "id": "c1",
                    "recording": {"slot": "audio1", "file": wav},
                    "start": 1.0,
                    "end": 2.0,
                    "text": "Hello there.",
                    "speaker": "Mara",
                    "portrayal": "on_screen",
                }],
            },
            "boxes": [
                {"id": "A", "track": "v1", "start": 0, "frames": 124, "cut": True, "seed": 7, "prompt": "A stage."},
            ],
        }
        tl_dlg = rules.parse(json.dumps(base_dlg_doc))
        dlg_key = rules.layout_key(tl_dlg, 0)
        dlg_events = dialogue.box_events(tl_dlg, 0, 39)
        dlg_speaks = dialogue.speaks(tl_dlg, 0)

        left_trimmed_dlg = copy.deepcopy(base_dlg_doc)
        left_trimmed_dlg["boxes"][0]["start"] = 24
        left_trimmed_dlg["boxes"][0]["trim_in"] = 24
        tl_dlg_trimmed = rules.parse(json.dumps(left_trimmed_dlg))
        self.assertEqual(rules.layout_key(tl_dlg_trimmed, 0), dlg_key)
        self.assertEqual(dialogue.box_events(tl_dlg_trimmed, 0, 39), dlg_events)
        self.assertEqual(dialogue.speaks(tl_dlg_trimmed, 0), dlg_speaks)

        moved_dlg = copy.deepcopy(base_dlg_doc)
        moved_dlg["boxes"][0]["start"] = 24
        self.assertNotEqual(rules.layout_key(rules.parse(json.dumps(moved_dlg)), 0), dlg_key)

        # Important #3c: audio_tracks.for_box keeps identical base-take sample slice under NLE left-trim
        rate = 2400
        wave = torch.arange(rate * 10, dtype=torch.float32).view(1, 1, -1)
        sources = {"audio1": {"waveform": wave, "sample_rate": rate}}
        sliced_orig = audio_tracks.for_box(tl_dlg, 0, 39, sources)["audio1"]["waveform"]
        sliced_trimmed = audio_tracks.for_box(tl_dlg_trimmed, 0, 39, sources)["audio1"]["waveform"]
        self.assertTrue(torch.equal(sliced_orig, sliced_trimmed))


if __name__ == "__main__":
    unittest.main()
