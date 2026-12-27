"""Unit tests for native deterministic CPU cut transitions and J/L audio split edits."""

import json
import unittest
from dataclasses import asdict
from types import SimpleNamespace

from h3_continuity import cut_transitions

try:
    from h3_continuity import timeline as _timeline_mod
except ImportError:
    _timeline_mod = None


def _parse_cut_transitions_compat(raw):
    if _timeline_mod is not None:
        return _timeline_mod.parse(json.dumps(raw)).cut_transitions
    boxes = [
        SimpleNamespace(
            id=b["id"],
            frames=b["frames"],
            cut=bool(b.get("cut", i == 0)),
            track=b.get("track"),
            start=b.get("start"),
        )
        for i, b in enumerate(raw.get("boxes", []))
    ]
    parsed = SimpleNamespace(
        boxes=boxes,
        all_bridges=list(raw.get("bridges", [])),
    )

    def _prev(p, pos):
        return pos - 1 if pos > 0 else None

    def _fresh(p, pos):
        return pos == 0 or bool(p.boxes[pos].cut)

    return cut_transitions.parse_cut_transitions(
        raw.get("cut_transitions"),
        parsed,
        set(raw.get("requires", [])),
        error_fn=ValueError,
        previous_index_fn=_prev,
        is_fresh_fn=_fresh,
    )


def _two_clip_timeline(**extra):
    data = {
        "version": 1,
        "requires": [cut_transitions.FEATURE],
        "boxes": [
            {"id": "b1", "frames": 48, "seed": 1, "prompt": "Shot one"},
            {"id": "b2", "frames": 48, "seed": 2, "cut": True, "prompt": "Shot two"},
        ],
    }
    data.update(extra)
    return data


class CutTransitionsSchemaTests(unittest.TestCase):
    def test_requires_feature_gate_enforced(self):
        raw = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 48, "seed": 1, "prompt": "A"},
                {"id": "b2", "frames": 48, "seed": 2, "cut": True, "prompt": "B"},
            ],
            "cut_transitions": [
                {"before": "b2", "type": "cross_dissolve", "frames": 12},
            ],
        }
        with self.assertRaisesRegex(ValueError, "cut-transitions-1"):
            _parse_cut_transitions_compat(raw)

    def test_valid_visual_and_audio_transitions_parse_cleanly(self):
        raw = _two_clip_timeline(
            cut_transitions=[
                {
                    "before": "b2",
                    "type": "wipe",
                    "frames": 24,
                    "direction": "right",
                    "audio_offset": -12,
                    "audio_crossfade": 6,
                }
            ]
        )
        parsed = _parse_cut_transitions_compat(raw)
        self.assertEqual(len(parsed), 1)
        ct = parsed[0]
        self.assertEqual(ct["before"], "b2")
        self.assertEqual(ct["type"], "wipe")
        self.assertEqual(ct["frames"], 24)
        self.assertEqual(ct["direction"], "right")
        self.assertEqual(ct["audio_offset"], -12)
        self.assertEqual(ct["audio_crossfade"], 6)
        self.assertFalse(ct.get("bypass", False))

    def test_cut_transitions_do_not_change_box_layout_or_fields(self):
        if _timeline_mod is None:
            self.skipTest("torch not installed")
        base_tl = _timeline_mod.parse(json.dumps(_two_clip_timeline()))
        with_tr = _timeline_mod.parse(
            json.dumps(
                _two_clip_timeline(
                    cut_transitions=[
                        {
                            "before": "b2",
                            "type": "cross_dissolve",
                            "frames": 24,
                            "audio_offset": 10,
                            "audio_crossfade": 8,
                        }
                    ]
                )
            )
        )
        self.assertEqual([asdict(b) for b in base_tl.boxes], [asdict(b) for b in with_tr.boxes])
        self.assertNotIn("cut_transitions", asdict(with_tr.boxes[0]))
        self.assertNotIn("cut_transitions", asdict(with_tr.boxes[1]))

    def test_bounds_and_seam_validation(self):
        bad_cases = [
            # Out-of-bounds frames
            [{"before": "b2", "type": "cross_dissolve", "frames": 73}],
            [{"before": "b2", "type": "cross_dissolve", "frames": -1}],
            # Invalid type / direction
            [{"before": "b2", "type": "star_wipe", "frames": 12}],
            [{"before": "b2", "type": "wipe", "frames": 12, "direction": "diagonal"}],
            # Audio bounds
            [{"before": "b2", "type": "none", "frames": 0, "audio_offset": -73}],
            [{"before": "b2", "type": "none", "frames": 0, "audio_offset": 73}],
            [{"before": "b2", "type": "none", "frames": 0, "audio_crossfade": 73}],
            [{"before": "b2", "type": "none", "frames": 0, "audio_crossfade": -1}],
            # First clip cannot have a cut transition
            [{"before": "b1", "type": "cross_dissolve", "frames": 12}],
            # Duplicate target
            [
                {"before": "b2", "type": "cross_dissolve", "frames": 12},
                {"before": "b2", "type": "dip_to_black", "frames": 12},
            ],
        ]
        for case in bad_cases:
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    _parse_cut_transitions_compat(_two_clip_timeline(cut_transitions=case))

        # Continuing clip (cut=False) rejects cut_transition
        cont = _two_clip_timeline(
            cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12}]
        )
        cont["boxes"][1]["cut"] = False
        with self.assertRaises(ValueError):
            _parse_cut_transitions_compat(cont)

    def test_bridge_conflict_and_bypass_rules(self):
        # Active bridge + active visual cut transition -> error
        conflict = _two_clip_timeline(
            requires=[cut_transitions.FEATURE, "join-bridges-1"],
            bridges=[{"before": "b2", "mode": "edit", "left_frames": 10, "right_frames": 10, "prompt": "pan"}],
            cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12}],
        )
        with self.assertRaisesRegex(ValueError, "conflicts with an active AI bridge"):
            _parse_cut_transitions_compat(conflict)

        # Bypassed bridge + active visual cut transition -> allowed
        bypassed_bridge = _two_clip_timeline(
            requires=[cut_transitions.FEATURE, "join-bridges-1"],
            bridges=[
                {
                    "before": "b2",
                    "mode": "edit",
                    "left_frames": 10,
                    "right_frames": 10,
                    "prompt": "pan",
                    "bypass": True,
                }
            ],
            cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12}],
        )
        parsed = _parse_cut_transitions_compat(bypassed_bridge)
        self.assertEqual(len(parsed), 1)

        # Active bridge + bypassed visual cut transition -> allowed
        bypassed_tr = _two_clip_timeline(
            requires=[cut_transitions.FEATURE, "join-bridges-1"],
            bridges=[{"before": "b2", "mode": "edit", "left_frames": 10, "right_frames": 10, "prompt": "pan"}],
            cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12, "bypass": True}],
        )
        parsed2 = _parse_cut_transitions_compat(bypassed_tr)
        self.assertTrue(parsed2[0]["bypass"])

        # Active bridge + audio-only J/L split (type="none") -> allowed
        audio_only = _two_clip_timeline(
            requires=[cut_transitions.FEATURE, "join-bridges-1"],
            bridges=[{"before": "b2", "mode": "edit", "left_frames": 10, "right_frames": 10, "prompt": "pan"}],
            cut_transitions=[
                {"before": "b2", "type": "none", "frames": 0, "audio_offset": -12, "audio_crossfade": 6}
            ],
        )
        parsed3 = _parse_cut_transitions_compat(audio_only)
        self.assertEqual(parsed3[0]["audio_offset"], -12)

    def test_full_video_fingerprint_changes_with_cut_transitions(self):
        try:
            from h3_continuity import store
        except ImportError:
            self.skipTest("torch not installed")
        base = store.full_video_fingerprint(
            [("b1", "t1", 0), ("b2", "t2", 0)],
            audio_clips=[],
            cut_transitions=[],
        )
        dissolve = store.full_video_fingerprint(
            [("b1", "t1", 0), ("b2", "t2", 0)],
            audio_clips=[],
            cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12}],
        )
        bypassed = store.full_video_fingerprint(
            [("b1", "t1", 0), ("b2", "t2", 0)],
            audio_clips=[],
            cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12, "bypass": True}],
        )
        jl_split = store.full_video_fingerprint(
            [("b1", "t1", 0), ("b2", "t2", 0)],
            audio_clips=[],
            cut_transitions=[{"before": "b2", "type": "none", "frames": 0, "audio_offset": -8, "audio_crossfade": 4}],
        )
        self.assertNotEqual(base, dissolve)
        self.assertEqual(base, bypassed)
        self.assertNotEqual(base, jl_split)
        self.assertNotEqual(dissolve, jl_split)


class CutTransitionsMathTests(unittest.TestCase):
    def test_transition_span_clamping(self):
        # Centered around cut, clamped to available clip frames (borrowing from longer side when needed)
        self.assertEqual(cut_transitions.transition_span(24, 48, 48), (12, 12))
        self.assertEqual(cut_transitions.transition_span(25, 48, 48), (12, 13))
        self.assertEqual(cut_transitions.transition_span(72, 20, 48), (20, 48))
        self.assertEqual(cut_transitions.transition_span(0, 48, 48), (0, 0))
        self.assertEqual(cut_transitions.transition_span(12, 0, 48), (0, 0))

    def test_resolve_audio_cut_bounds_and_handle_usage(self):
        # J-cut (-12f): shifts boundary 12f earlier into clip A, consuming B's pre-roll handle first
        spec = cut_transitions.resolve_audio_cut(
            offset_frames=-12,
            crossfade_frames=6,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=0,
            curr_head_handle_samples=24000,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec["shift_samples"], -12000)
        self.assertEqual(spec["fade_samples"], 6000)
        self.assertEqual(spec["used_handle_samples"], 12000)

        # L-cut (+12f): shifts boundary 12f later into clip B
        spec_l = cut_transitions.resolve_audio_cut(
            offset_frames=12,
            crossfade_frames=8,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=24000,
            curr_head_handle_samples=0,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_l["shift_samples"], 12000)
        self.assertEqual(spec_l["fade_samples"], 8000)
        self.assertEqual(spec_l["used_handle_samples"], 12000)

        # Raised cosine weights sum to 1.0
        w_out, w_in = cut_transitions.raised_cosine_weights(8)
        self.assertEqual(len(w_out), 8)
        for wo, wi in zip(w_out, w_in):
            self.assertAlmostEqual(wo + wi, 1.0, places=6)

    def test_blend_frame_visual_modes_and_hdr_safety(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed")

        a = np.full((16, 16, 3), 0.2, dtype=np.float32)
        b = np.full((16, 16, 3), 0.8, dtype=np.float32)

        # Cross dissolve midpoint = 0.5
        mid = cut_transitions.blend_frame(a, b, "cross_dissolve", 0.5)
        self.assertTrue(np.allclose(mid, 0.5, atol=1e-5))

        # Dip to black midpoint = 0.0, quarter = half of A, 3/4 = half of B
        self.assertTrue(np.allclose(cut_transitions.blend_frame(a, b, "dip_to_black", 0.5), 0.0, atol=1e-5))
        self.assertTrue(np.allclose(cut_transitions.blend_frame(a, b, "dip_to_black", 0.25), 0.1, atol=1e-5))
        self.assertTrue(np.allclose(cut_transitions.blend_frame(a, b, "dip_to_black", 0.75), 0.4, atol=1e-5))

        # Dip to white midpoint = 1.0
        self.assertTrue(np.allclose(cut_transitions.blend_frame(a, b, "dip_to_white", 0.5), 1.0, atol=1e-5))

        # Directional wipes: check left/right/up/down polarity at midpoint (b=0.8 > a=0.2)
        wl = cut_transitions.blend_frame(a, b, "wipe", 0.5, "left")
        self.assertGreater(float(wl[8, 14, 0]), float(wl[8, 1, 0]))
        wr = cut_transitions.blend_frame(a, b, "wipe", 0.5, "right")
        self.assertGreater(float(wr[8, 1, 0]), float(wr[8, 14, 0]))
        wu = cut_transitions.blend_frame(a, b, "wipe", 0.5, "up")
        self.assertGreater(float(wu[14, 8, 0]), float(wu[1, 8, 0]))
        wd = cut_transitions.blend_frame(a, b, "wipe", 0.5, "down")
        self.assertGreater(float(wd[1, 8, 0]), float(wd[14, 8, 0]))

        # HDR-safe clamping: out-of-range inputs stay clipped in [0, 1]
        hdr_a = np.full((4, 4, 3), 1.5, dtype=np.float32)
        hdr_b = np.full((4, 4, 3), -0.3, dtype=np.float32)
        out = cut_transitions.blend_frame(hdr_a, hdr_b, "cross_dissolve", 0.25)
        self.assertGreaterEqual(float(out.min()), 0.0)
        self.assertLessEqual(float(out.max()), 1.0)


class CutTransitionsMediaAudioTests(unittest.TestCase):
    def test_assemble_audio_jl_split_preserves_length_and_shifts_boundary(self):
        try:
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        sr = 24000
        # 2 seconds each: clip A = +1.0, clip B = -1.0
        a = torch.ones((1, 2, sr * 2), dtype=torch.float32)
        b = -torch.ones((1, 2, sr * 2), dtype=torch.float32)
        # J-cut of -12 frames (-0.5s at 24 fps) with 0 crossfade
        cut_audio = [
            None,
            {
                "offset_frames": -12,
                "crossfade_frames": 0,
                "post_roll_a": None,
                "pre_roll_b": -torch.ones((1, 2, sr), dtype=torch.float32),
            },
        ]
        out = media.assemble_audio([a, b], [0, 0], fps=24, sr=sr, cut_audio=cut_audio)
        self.assertEqual(out.shape[-1], sr * 4)
        # At 1.25s (before J-cut at 1.5s) -> still clip A (+1)
        self.assertGreater(float(out[0, 0, int(1.25 * sr)]), 0.9)
        # At 1.75s (after J-cut at 1.5s, before visual cut at 2.0s) -> already clip B (-1)
        self.assertLess(float(out[0, 0, int(1.75 * sr)]), -0.9)


if __name__ == "__main__":
    unittest.main()
