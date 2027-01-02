"""Unit tests for native deterministic CPU cut transitions and J/L audio split edits."""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from dataclasses import asdict, fields
from types import SimpleNamespace

from h3_continuity import cut_transitions

try:
    from h3_continuity import timeline as _timeline_mod
except ImportError:
    _timeline_mod = None

_HAS_COMFY_RUNTIME = (
    importlib.util.find_spec("folder_paths") is not None
    and importlib.util.find_spec("comfy_api") is not None
)


def _parse_cut_transitions_compat(raw):
    if _timeline_mod is not None and _HAS_COMFY_RUNTIME:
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
        box_field_names = {f.name for f in fields(_timeline_mod.Box)}
        self.assertNotIn("cut_transitions", box_field_names)
        timeline_field_names = {f.name for f in fields(_timeline_mod.Timeline)}
        self.assertIn("cut_transitions", timeline_field_names)
        if _HAS_COMFY_RUNTIME:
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
            bridges=[{"before": "b2", "mode": "edit", "left": 10, "right": 10, "prompt": "pan"}],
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
                    "left": 10,
                    "right": 10,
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
            bridges=[{"before": "b2", "mode": "edit", "left": 10, "right": 10, "prompt": "pan"}],
            cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12, "bypass": True}],
        )
        parsed2 = _parse_cut_transitions_compat(bypassed_tr)
        self.assertTrue(parsed2[0]["bypass"])

        # Active bridge + audio-only J/L split (type="none") -> allowed at parse time for backwards compatibility
        # with saved timelines and Web UI parity (audio assembly silently ignores cut_audio across active bridges)
        audio_only = _two_clip_timeline(
            requires=[cut_transitions.FEATURE, "join-bridges-1"],
            bridges=[{"before": "b2", "mode": "edit", "left": 10, "right": 10, "prompt": "pan"}],
            cut_transitions=[
                {"before": "b2", "type": "none", "frames": 0, "audio_offset": -12, "audio_crossfade": 6}
            ],
        )
        parsed3 = _parse_cut_transitions_compat(audio_only)
        self.assertEqual(parsed3[0]["audio_offset"], -12)
        self.assertEqual(parsed3[0]["audio_crossfade"], 6)

    def test_full_video_fingerprint_changes_with_cut_transitions(self):
        try:
            from h3_continuity import store
        except ImportError:
            self.skipTest("torch/safetensors not installed")
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("seg1.mp4", "seg2.mp4"):
                with open(os.path.join(tmp, name), "wb") as handle:
                    handle.write(b"dummy")
            manifest = {
                "segments": [
                    {"stem": "seg1", "video": {"file": "seg1.mp4"}},
                    {"stem": "seg2", "video": {"file": "seg2.mp4"}},
                ]
            }
            base = store.full_video_fingerprint(
                tmp,
                manifest,
                cut_transitions=cut_transitions.fingerprint_payload([]),
            )
            dissolve = store.full_video_fingerprint(
                tmp,
                manifest,
                cut_transitions=cut_transitions.fingerprint_payload(
                    [{"before": "b2", "type": "cross_dissolve", "frames": 12}]
                ),
            )
            bypassed = store.full_video_fingerprint(
                tmp,
                manifest,
                cut_transitions=cut_transitions.fingerprint_payload(
                    [{"before": "b2", "type": "cross_dissolve", "frames": 12, "bypass": True}]
                ),
            )
            jl_split = store.full_video_fingerprint(
                tmp,
                manifest,
                cut_transitions=cut_transitions.fingerprint_payload(
                    [{"before": "b2", "type": "none", "frames": 0, "audio_offset": -8, "audio_crossfade": 4}]
                ),
            )
            self.assertIsNotNone(base)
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
        # J-cut (-12f) with 24f head handle: shifts 12f earlier, symmetric 6f crossfade uses remaining 12f left & 12f right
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
        self.assertEqual(spec["fade_left_samples"], 3000)
        self.assertEqual(spec["fade_right_samples"], 3000)
        self.assertEqual(spec["used_handle_samples"], 12000)

        # J-cut (-12f) with partial 6f head handle: shift clamps to -6f, crossfade shifts asymmetrically to right overlap
        spec_j_partial = cut_transitions.resolve_audio_cut(
            offset_frames=-12,
            crossfade_frames=6,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=0,
            curr_head_handle_samples=6000,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_j_partial["shift_samples"], -6000)
        self.assertEqual(spec_j_partial["used_handle_samples"], 6000)
        self.assertEqual(spec_j_partial["fade_samples"], 6000)
        self.assertEqual(spec_j_partial["fade_left_samples"], 0)
        self.assertEqual(spec_j_partial["fade_right_samples"], 6000)

        # J-cut (-12f) with zero head handle: shift clamps to 0 and no fake crossfade overlap exists
        spec_j_zero = cut_transitions.resolve_audio_cut(
            offset_frames=-12,
            crossfade_frames=6,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=0,
            curr_head_handle_samples=0,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_j_zero["shift_samples"], 0)
        self.assertEqual(spec_j_zero["used_handle_samples"], 0)
        self.assertEqual(spec_j_zero["fade_samples"], 0)

        # L-cut (+12f) with 24f tail handle: shifts 12f later into clip B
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
        self.assertEqual(spec_l["fade_left_samples"], 4000)
        self.assertEqual(spec_l["fade_right_samples"], 4000)
        self.assertEqual(spec_l["used_handle_samples"], 12000)

        # L-cut (+12f) with zero tail handle: shift clamps to 0
        spec_l_zero = cut_transitions.resolve_audio_cut(
            offset_frames=12,
            crossfade_frames=8,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=0,
            curr_head_handle_samples=0,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_l_zero["shift_samples"], 0)
        self.assertEqual(spec_l_zero["used_handle_samples"], 0)
        self.assertEqual(spec_l_zero["fade_samples"], 0)

        # Single-side handle crossfades borrow asymmetrically onto whichever side has handles
        spec_left_only = cut_transitions.resolve_audio_cut(
            offset_frames=0,
            crossfade_frames=6,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=0,
            curr_head_handle_samples=6000,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_left_only["fade_samples"], 6000)
        self.assertEqual(spec_left_only["fade_left_samples"], 6000)
        self.assertEqual(spec_left_only["fade_right_samples"], 0)

        spec_right_only = cut_transitions.resolve_audio_cut(
            offset_frames=0,
            crossfade_frames=6,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=6000,
            curr_head_handle_samples=0,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_right_only["fade_samples"], 6000)
        self.assertEqual(spec_right_only["fade_left_samples"], 0)
        self.assertEqual(spec_right_only["fade_right_samples"], 6000)

        # Untrimmed cut (zero handles on both sides) has zero real overlap -> 0 crossfade samples
        spec_zero = cut_transitions.resolve_audio_cut(
            offset_frames=0,
            crossfade_frames=6,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=0,
            curr_head_handle_samples=0,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_zero["shift_samples"], 0)
        self.assertEqual(spec_zero["fade_samples"], 0)
        self.assertEqual(spec_zero["fade_left_samples"], 0)
        self.assertEqual(spec_zero["fade_right_samples"], 0)

        # Short clips with handles bound crossfade width to visible spans on each side
        spec_short = cut_transitions.resolve_audio_cut(
            offset_frames=0,
            crossfade_frames=6,
            prev_visible_samples=1000,
            curr_visible_samples=800,
            prev_tail_handle_samples=4000,
            curr_head_handle_samples=4000,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_short["fade_samples"], 1800)
        self.assertEqual(spec_short["fade_left_samples"], 1000)
        self.assertEqual(spec_short["fade_right_samples"], 800)

        # Zero visible span on either side returns all zeros immediately
        for prev_v, curr_v in ((0, 48000), (48000, 0), (0, 0)):
            spec_empty = cut_transitions.resolve_audio_cut(
                offset_frames=12,
                crossfade_frames=8,
                prev_visible_samples=prev_v,
                curr_visible_samples=curr_v,
                prev_tail_handle_samples=24000,
                curr_head_handle_samples=24000,
                sample_rate=24000,
                fps=24.0,
            )
            self.assertEqual(spec_empty["shift_samples"], 0)
            self.assertEqual(spec_empty["fade_samples"], 0)
            self.assertEqual(spec_empty["fade_left_samples"], 0)
            self.assertEqual(spec_empty["fade_right_samples"], 0)
            self.assertEqual(spec_empty["used_handle_samples"], 0)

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

        def _srgb_lin(v):
            return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

        def _lin_srgb(e):
            return e * 12.92 if e <= 0.0031308 else 1.055 * (e ** (1.0 / 2.4)) - 0.055

        a = np.full((16, 16, 3), 0.2, dtype=np.float32)
        b = np.full((16, 16, 3), 0.8, dtype=np.float32)

        # Linear-light sRGB cross dissolve midpoint is brighter than naive 0.5
        expected_mid = _lin_srgb(0.5 * (_srgb_lin(0.2) + _srgb_lin(0.8)))
        mid = cut_transitions.blend_frame(a, b, "cross_dissolve", 0.5, space="sRGB")
        self.assertTrue(np.allclose(mid, expected_mid, atol=1e-5))
        self.assertGreater(float(mid.mean()), 0.55)

        # Dip to black in linear sRGB: midpoint = 0.0, quarter = half linear A, 3/4 = half linear B
        self.assertTrue(np.allclose(cut_transitions.blend_frame(a, b, "dip_to_black", 0.5), 0.0, atol=1e-5))
        self.assertTrue(
            np.allclose(
                cut_transitions.blend_frame(a, b, "dip_to_black", 0.25),
                _lin_srgb(0.5 * _srgb_lin(0.2)),
                atol=1e-5,
            )
        )
        self.assertTrue(
            np.allclose(
                cut_transitions.blend_frame(a, b, "dip_to_black", 0.75),
                _lin_srgb(0.5 * _srgb_lin(0.8)),
                atol=1e-5,
            )
        )

        # Dip to white midpoint = 1.0 in sRGB
        self.assertTrue(np.allclose(cut_transitions.blend_frame(a, b, "dip_to_white", 0.5, space="sRGB"), 1.0, atol=1e-5))

        # HDR PQ dip_to_white targets SDR reference white (203 nits ~= 0.5807 PQ signal), NOT 1.0 (10,000 nits)
        pq_white = cut_transitions.blend_frame(a, b, "dip_to_white", 0.5, space="HDR PQ")
        self.assertTrue(np.allclose(pq_white, 0.5806889, atol=1e-4))
        pq_mid = cut_transitions.blend_frame(a, b, "cross_dissolve", 0.5, space="HDR PQ")
        self.assertGreater(float(pq_mid.mean()), 0.5)

        # HDR HLG dip_to_white targets 75% HLG signal (BT.2408 SDR reference white), NOT 1.0
        hlg_white = cut_transitions.blend_frame(a, b, "dip_to_white", 0.5, space="HDR")
        self.assertTrue(np.allclose(hlg_white, 0.75, atol=1e-5))
        hlg_mid = cut_transitions.blend_frame(a, b, "cross_dissolve", 0.5, space="HDR")
        self.assertGreater(float(hlg_mid.mean()), 0.5)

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
        for sp in ("sRGB", "HDR", "HDR PQ"):
            out = cut_transitions.blend_frame(hdr_a, hdr_b, "cross_dissolve", 0.25, space=sp)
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
        # 48 frames = 2.0s each at 24 fps; clip B has 24 frames (1.0s) of head handle before visible start
        a = torch.ones((2, sr * 2), dtype=torch.float32)
        b = -torch.ones((2, sr * 3), dtype=torch.float32)
        parts = [
            (48, 0, a, sr, None, None),
            (72, 24, b, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
        ]
        out, out_sr = media.assemble_audio(parts, crossfade_seconds=0.0)
        self.assertEqual(out_sr, sr)
        self.assertEqual(out.shape, (2, sr * 4))
        # At 1.25s (before J-cut at 1.5s) -> still clip A (+1)
        self.assertGreater(float(out[0, int(1.25 * sr)]), 0.9)
        # At 1.75s (after J-cut at 1.5s, before visual cut at 2.0s) -> already clip B (-1)
        self.assertLess(float(out[0, int(1.75 * sr)]), -0.9)

    def test_assemble_audio_jl_lip_sync_alignment_with_and_without_handles(self):
        try:
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        sr = 24000
        orig_start_b = sr * 2  # 48 frames at 24 fps
        # Distinct monotonic ramps so any sample shift or duplication immediately fails lip-sync assertions
        a_base = torch.linspace(0.1, 0.4, sr * 2, dtype=torch.float32).repeat(2, 1)
        a_with_tail = torch.linspace(0.1, 0.55, sr * 3, dtype=torch.float32).repeat(2, 1)
        b_no_handle = torch.linspace(-0.2, -0.8, sr * 2, dtype=torch.float32).repeat(2, 1)
        b_partial_handle = torch.linspace(-0.1, -0.8, int(sr * 2.25), dtype=torch.float32).repeat(2, 1)
        b_with_handle = torch.linspace(-0.05, -0.8, sr * 3, dtype=torch.float32).repeat(2, 1)

        # 1) J-cut (-12f) WITH full head handle (24f = 1.0s): boundary shifts to 1.5s, orig_starts[1] stays synced to b[:, locals_[1]]
        out, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (72, 24, b_with_handle, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out.shape, (2, sr * 4))
        self.assertAlmostEqual(float(out[0, int(1.25 * sr)]), float(a_base[0, int(1.25 * sr)]), places=5)
        self.assertAlmostEqual(float(out[0, int(1.75 * sr)]), float(b_with_handle[0, int(0.75 * sr)]), places=5)
        self.assertAlmostEqual(float(out[0, orig_start_b]), float(b_with_handle[0, sr]), places=5)
        self.assertAlmostEqual(float(out[0, -1]), float(b_with_handle[0, -1]), places=5)

        # 2) J-cut (-12f) WITH partial head handle (6f = 0.25s): clamps shift to -6f (1.75s) with zero duplication
        out_partial_j, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (54, 6, b_partial_handle, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_partial_j.shape, (2, sr * 4))
        self.assertTrue(torch.allclose(out_partial_j[:, : int(1.75 * sr)], a_base[:, : int(1.75 * sr)], atol=1e-6))
        self.assertTrue(torch.allclose(out_partial_j[:, int(1.75 * sr) :], b_partial_handle, atol=1e-6))

        # 3) J-cut (-12f) with ZERO head handle: clamps shift to 0 (no duplicated head audio, exact lip-sync)
        out_zero_j, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (48, 0, b_no_handle, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_zero_j.shape, (2, sr * 4))
        self.assertTrue(torch.allclose(out_zero_j[:, :orig_start_b], a_base, atol=1e-6))
        self.assertTrue(torch.allclose(out_zero_j[:, orig_start_b:], b_no_handle, atol=1e-6))

        # 4) J-cut (-12f) with ZERO head handle AND crossfade (6f): clamps shift/fade to 0 and declicks without replay
        out_zero_j_xf, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (48, 0, b_no_handle, sr, None, {"offset_frames": -12, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_zero_j_xf.shape, (2, sr * 4))
        declick_pad = round(0.003 * sr) + 2
        self.assertTrue(torch.allclose(out_zero_j_xf[:, : orig_start_b - declick_pad], a_base[:, : orig_start_b - declick_pad], atol=1e-6))
        self.assertTrue(torch.allclose(out_zero_j_xf[:, orig_start_b + declick_pad :], b_no_handle[:, declick_pad:], atol=1e-6))
        step_jump = abs(float(out_zero_j_xf[0, orig_start_b]) - float(out_zero_j_xf[0, orig_start_b - 1]))
        self.assertLess(step_jump, 0.01)

        # 5) L-cut (+12f) WITH tail handle (24f = 1.0s): A trails to 2.5s, B enters in sync at 2.5s
        out_l, _ = media.assemble_audio(
            [
                (48, 0, a_with_tail, sr, None, None),
                (48, 0, b_no_handle, sr, None, {"offset_frames": 12, "crossfade_frames": 0}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_l.shape, (2, sr * 4))
        self.assertAlmostEqual(float(out_l[0, int(2.25 * sr)]), float(a_with_tail[0, int(2.25 * sr)]), places=5)
        self.assertAlmostEqual(float(out_l[0, int(2.5 * sr)]), float(b_no_handle[0, int(0.5 * sr)]), places=5)
        self.assertAlmostEqual(float(out_l[0, -1]), float(b_no_handle[0, -1]), places=5)

        # 6) L-cut (+12f) with ZERO tail handle: clamps shift to 0 (no duplicated tail audio, exact lip-sync)
        out_zero_l, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (48, 0, b_no_handle, sr, None, {"offset_frames": 12, "crossfade_frames": 0}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_zero_l.shape, (2, sr * 4))
        self.assertTrue(torch.allclose(out_zero_l[:, :orig_start_b], a_base, atol=1e-6))
        self.assertTrue(torch.allclose(out_zero_l[:, orig_start_b:], b_no_handle, atol=1e-6))

        # 7) Asymmetric single-side handle crossfade (B has 6f head handle, A has 0 tail handle):
        #    crossfade shifts entirely onto [orig_start_b - 6000, orig_start_b) with zero replay and smooth boundaries
        out_asym, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (54, 6, b_partial_handle, sr, None, {"offset_frames": 0, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_asym.shape, (2, sr * 4))
        c0 = orig_start_b - 6000
        self.assertTrue(torch.allclose(out_asym[:, :c0], a_base[:, :c0], atol=1e-6))
        self.assertTrue(torch.allclose(out_asym[:, orig_start_b:], b_partial_handle[:, 6000:], atol=1e-6))
        # Boundary continuity at c0 and orig_start_b (no step click from offset clamping)
        self.assertLess(abs(float(out_asym[0, c0]) - float(out_asym[0, c0 - 1])), 1e-3)
        self.assertLess(abs(float(out_asym[0, orig_start_b]) - float(out_asym[0, orig_start_b - 1])), 1e-3)
        # Midpoint of asymmetric fade blends aligned samples a_base[c0 + 3000] and b_partial_handle[3000]
        mid_expected = 0.5 * (float(a_base[0, c0 + 3000]) + float(b_partial_handle[0, 3000]))
        self.assertAlmostEqual(float(out_asym[0, c0 + 3000]), mid_expected, places=3)

    def test_assemble_entry_audio_with_cut_audio_and_trim_handle(self):
        try:
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        sr = 24000
        a = torch.full((2, sr * 2), 0.75, dtype=torch.float32)
        # Clip B has 12 frames (0.5s) of trim_start_frames head handle + 48 visible frames (2.0s)
        b = torch.linspace(-0.25, -0.75, int(sr * 2.5), dtype=torch.float32).repeat(2, 1)
        items = [
            ({"context_frames": 0, "trim_start_frames": 0}, 0, 48, 48, a, sr, True, False),
            ({"context_frames": 0, "trim_start_frames": 12}, 0, 48, 48, b, sr, True, False),
        ]
        cut_audio = [
            None,
            {"offset_frames": -12, "crossfade_frames": 4},
        ]
        out, out_sr = media.assemble_entry_audio(items, crossfade_seconds=0.0, cut_audio=cut_audio)
        self.assertEqual(out_sr, sr)
        self.assertEqual(out.shape, (2, sr * 4))
        # Before J-cut + half-fade (~1.42s): clip A (+0.75)
        self.assertAlmostEqual(float(out[0, int(1.25 * sr)]), 0.75, places=5)
        # Inside J-cut pre-roll after fade (1.75s): clip B's head handle at 0.25s
        self.assertAlmostEqual(float(out[0, int(1.75 * sr)]), float(b[0, int(0.25 * sr)]), places=5)
        # At visual cut (2.0s): exact lip-sync to b[:, 0.5s]
        self.assertAlmostEqual(float(out[0, sr * 2]), float(b[0, int(0.5 * sr)]), places=5)

    def test_build_full_video_preserves_frame_count_and_flushes_a_tail_on_short_window(self):
        try:
            import av
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch/av not installed")

        with tempfile.TemporaryDirectory() as tmp:
            clip_a = os.path.join(tmp, "a.mp4")
            clip_b = os.path.join(tmp, "b.mp4")
            out_normal = os.path.join(tmp, "out_normal.mp4")
            out_short = os.path.join(tmp, "out_short.mp4")

            img_a = torch.full((12, 32, 32, 3), 0.2, dtype=torch.float32)
            img_b = torch.full((12, 32, 32, 3), 0.8, dtype=torch.float32)
            media.write_segment_video(clip_a, img_a, fps=24, crf=23)
            media.write_segment_video(clip_b, img_b, fps=24, crf=23)

            tr = [None, {"type": "cross_dissolve", "frames": 8, "direction": "left"}]

            # Standard 2-clip transition: 12 + 12 = 24 frames exact
            report = {}
            media.build_full_video(out_normal, [clip_a, clip_b], None, crf=23, transitions=tr, report=report)
            self.assertFalse(report["copy"])
            self.assertEqual(report["applied_transitions"], 1)
            with av.open(out_normal) as c:
                frames_normal = sum(1 for _ in c.decode(video=0))
            self.assertEqual(frames_normal, 24)

            # Trailing window starts past end of clip_b (0 decoded frames): buffered a_tail must still flush!
            media.build_full_video(
                out_short,
                [(clip_a, 0, 12), (clip_b, 20, 4)],
                None,
                crf=23,
                transitions=tr,
            )
            with av.open(out_short) as c:
                frames_short = sum(1 for _ in c.decode(video=0))
            self.assertEqual(frames_short, 12)

    def test_assemble_audio_untrimmed_crossfade_avoids_dip_and_declicks(self):
        try:
            import math
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        sr = 24000
        orig_start_b = sr * 2
        declick_half = round(0.003 * sr)

        # 1) Same-polarity constant signal with zero handles: must NOT dip into zero-padded silence
        a_pos = torch.ones((2, sr * 2), dtype=torch.float32)
        b_pos = torch.ones((2, sr * 2), dtype=torch.float32)
        out_same, _ = media.assemble_audio(
            [
                (48, 0, a_pos, sr, None, None),
                (48, 0, b_pos, sr, None, {"offset_frames": 0, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.0,
        )
        window = out_same[0, orig_start_b - 4000 : orig_start_b + 4000]
        self.assertGreater(float(window.min()), 0.999)

        # 2) Monotonic ramp signals with zero handles: no sample replay/time shift, exact lip-sync outside +/-3ms declick
        a_ramp = torch.linspace(0.1, 0.4, sr * 2, dtype=torch.float32).repeat(2, 1)
        b_ramp = torch.linspace(0.8, 0.95, sr * 2, dtype=torch.float32).repeat(2, 1)
        out_ramp, _ = media.assemble_audio(
            [
                (48, 0, a_ramp, sr, None, None),
                (48, 0, b_ramp, sr, None, {"offset_frames": 0, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertTrue(torch.allclose(out_ramp[:, : orig_start_b - declick_half], a_ramp[:, : orig_start_b - declick_half], atol=1e-6))
        self.assertTrue(torch.allclose(out_ramp[:, orig_start_b + declick_half :], b_ramp[:, declick_half:], atol=1e-6))
        ramp_win = out_ramp[0, orig_start_b - declick_half : orig_start_b + declick_half]
        self.assertGreaterEqual(float(ramp_win.min()), 0.39)
        self.assertLessEqual(float(ramp_win.max()), 0.81)
        self.assertLess(abs(float(out_ramp[0, orig_start_b]) - float(out_ramp[0, orig_start_b - 1])), 0.01)

        # 3) Opposite-phase sine waves with zero handles: declicks smoothly at cut without replaying audio at c0/c1
        t = torch.arange(sr * 2, dtype=torch.float32) / sr
        a_sine = torch.sin(2.0 * math.pi * 220.0 * t + 0.5).repeat(2, 1)
        b_sine = (-torch.sin(2.0 * math.pi * 330.0 * t + 1.2)).repeat(2, 1)
        out_sine, _ = media.assemble_audio(
            [
                (48, 0, a_sine, sr, None, None),
                (48, 0, b_sine, sr, None, {"offset_frames": 0, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertTrue(torch.allclose(out_sine[:, : orig_start_b - declick_half], a_sine[:, : orig_start_b - declick_half], atol=1e-6))
        self.assertTrue(torch.allclose(out_sine[:, orig_start_b + declick_half :], b_sine[:, declick_half:], atol=1e-6))
        # No boundary clicks at cut or at former c0/c1 (+/-3000) positions
        for pos in (orig_start_b - 3000, orig_start_b, orig_start_b + 3000):
            self.assertLess(abs(float(out_sine[0, pos]) - float(out_sine[0, pos - 1])), 0.1)

        # 4) Short decoded waveform: overlap clamps safely to actual waveform length and deficit tapers cleanly
        a_short = torch.ones((2, sr * 2 - 4000), dtype=torch.float32)
        b_with_handle = torch.full((2, int(sr * 2.25)), 0.5, dtype=torch.float32)
        out_short, _ = media.assemble_audio(
            [
                (48, 0, a_short, sr, None, None),
                (54, 6, b_with_handle, sr, None, {"offset_frames": 0, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.01,
        )
        self.assertEqual(out_short.shape, (2, sr * 4))
        # Tapered end of short clip A before silence gap should approach 0 (no abrupt click into zero-padding)
        self.assertLess(abs(float(out_short[0, sr * 2 - 4001])), 0.05)
        self.assertAlmostEqual(float(out_short[0, sr * 2 - 3999]), 0.0, places=5)

    def test_assemble_audio_short_incoming_clip_with_right_crossfade_retapers_tail(self):
        try:
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        sr = 24000
        # Clip A: 48f visible + 24f tail handle (+0.8); Clip B: declared 48f visible, zero head handle,
        # but decoded waveform is short (only 6f = 6000 samples, constant -0.8).
        # Boundary 1 applies an asymmetric right-side crossfade of 6000 samples reaching real_end.
        a = torch.full((2, sr * 3), 0.8, dtype=torch.float32)
        b_short = torch.full((2, 6000), -0.8, dtype=torch.float32)
        out, _ = media.assemble_audio(
            [
                (48, 0, a, sr, None, None),
                (48, 0, b_short, sr, None, {"offset_frames": 0, "crossfade_frames": 8}),
            ],
            crossfade_seconds=0.02,
        )
        self.assertEqual(out.shape, (2, sr * 4))
        real_end = sr * 2 + 6000
        # Trailing silence past real_end must remain zero
        self.assertTrue(torch.allclose(out[:, real_end:], torch.zeros_like(out[:, real_end:]), atol=1e-6))
        # Tail taper must be applied *after* Loop 2 crossfade so there is no full-scale step into silence
        self.assertLess(abs(float(out[0, real_end - 1])), 0.05)
        self.assertLess(abs(float(out[0, real_end]) - float(out[0, real_end - 1])), 0.05)

    def test_assemble_audio_three_clips_adjacent_crossfades_and_continuation_fade_disjoint(self):
        try:
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        sr = 24000
        # 1) Three clips with a short middle clip B (8f = 8000 samples visible) and generous handles on all sides.
        #    Both cuts request 20f (20000 samples) crossfades -> each wants 10000 samples inside B (8000 samples wide).
        #    Disjoint clamping splits B's 8000 samples to 4000 (right of cut 1) + 4000 (left of cut 2) with zero clobber.
        a = torch.full((2, sr * 2 + 12000), 0.9, dtype=torch.float32)
        b = torch.full((2, 12000 + 8000 + 12000), -0.7, dtype=torch.float32)
        c = torch.full((2, 12000 + sr * 2), 0.6, dtype=torch.float32)
        out_adj, _ = media.assemble_audio(
            [
                (48, 0, a, sr, None, None),
                (20, 12, b, sr, None, {"offset_frames": 0, "crossfade_frames": 20}),
                (60, 12, c, sr, None, {"offset_frames": 0, "crossfade_frames": 20}),
            ],
            crossfade_seconds=0.0,
        )
        cut1 = sr * 2
        cut2 = sr * 2 + 8000
        mid = cut1 + 4000
        self.assertEqual(out_adj.shape, (2, sr * 4 + 8000))
        # No step clicks anywhere across the entire double-crossfade span
        span_diff = (out_adj[0, cut1 - 11000 : cut2 + 11000].diff()).abs()
        self.assertLess(float(span_diff.max()), 0.01)
        # Cut 1 finishes blending to B (-0.7) at mid - 1, and cut 2 starts blending from B (-0.7) at mid
        self.assertAlmostEqual(float(out_adj[0, mid - 1]), -0.7, places=2)
        self.assertAlmostEqual(float(out_adj[0, mid]), -0.7, places=2)

        # 2) Custom right-side crossfade on cut 1 followed by non-custom Loop-1 continuation fade on cut 2:
        #    cut 1's fade_r must reserve cut 2's Loop-1 continuation fade `[cut2 - fade_std, cut2)`.
        fade_sec = 0.25  # 6000 samples at 24 kHz inside 8000-sample clip B
        out_cont, _ = media.assemble_audio(
            [
                (48, 0, a, sr, None, None),
                (8, 0, torch.full((2, 8000), -0.6, dtype=torch.float32), sr, None, {"offset_frames": 0, "crossfade_frames": 20}),
                (60, 12, c, sr, None, None),
            ],
            crossfade_seconds=fade_sec,
        )
        self.assertEqual(out_cont.shape, (2, sr * 4 + 8000))
        # Cut 2's Loop-1 continuation fade [cut2 - 6000, cut2) must remain intact (smoothly reaching C = +0.6 at cut2)
        self.assertLess(abs(float(out_cont[0, cut2]) - float(out_cont[0, cut2 - 1])), 0.02)
        # And cut 1's right fade [cut1, cut1 + 2000) must transition smoothly into B (-0.6) before cut 2's fade begins
        self.assertAlmostEqual(float(out_cont[0, cut1 + 1999]), -0.6, places=2)

    def test_build_full_video_mixed_fps_resamples_trim_handles(self):
        try:
            import av
            import numpy as np
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch/av not installed")

        with tempfile.TemporaryDirectory() as tmp:
            clip_a = os.path.join(tmp, "a_24.mp4")
            clip_b = os.path.join(tmp, "b_48.mp4")
            out_path = os.path.join(tmp, "out_mixed.mp4")

            # Clip A (24 fps, 24 frames): visible 0..11 are dark red (0.15), post-roll 12..23 ramp up in red
            img_a = torch.zeros((24, 32, 32, 3), dtype=torch.float32)
            img_a[:12, :, :, 0] = 0.15
            for i in range(12):
                img_a[12 + i, :, :, 0] = 0.25 + 0.06 * i
            media.write_segment_video(clip_a, img_a, fps=24, crf=10)

            # Clip B (48 fps, 48 frames): pre-roll 0..23 ramp up in blue, visible 24..47 are bright blue (0.9)
            img_b = torch.zeros((48, 32, 32, 3), dtype=torch.float32)
            for i in range(24):
                img_b[i, :, :, 2] = 0.1 + 0.03 * i
            img_b[24:, :, :, 2] = 0.9
            media.write_segment_video(clip_b, img_b, fps=48, crf=10)

            # 12 frames at 24 fps -> 24 output frames at 48 fps (12 on A, 12 on B)
            tr = [None, {"type": "cross_dissolve", "frames": 12, "direction": "left"}]
            report = {}
            media.build_full_video(
                out_path,
                [(clip_a, 0, 12), (clip_b, 24, 24)],
                None,
                crf=10,
                transitions=tr,
                report=report,
            )
            self.assertEqual(report["applied_transitions"], 1)
            with av.open(out_path) as c:
                decoded = [f.to_ndarray(format="rgb24").astype(np.float32) / 255.0 for f in c.decode(video=0)]
            self.assertEqual(len(decoded), 48)

            # During B's half (frames 24..35), A's post-roll handle at 24fps is resampled to 48fps:
            # output frame 24 uses A post-roll src 12 (red=0.25), while frame 30 uses src 15 (red=0.43),
            # rather than raw 1:1 source offset which would already be at src 18 (red=0.61).
            # Check red channel at frame 24 (t=12.5/24) matches resampled src 12 (~0.25) and not frozen edge (0.15).
            a_edge_blend = cut_transitions.blend_frame(
                np.array([[[0.15, 0.0, 0.0]]], dtype=np.float32),
                np.array([[[0.0, 0.0, 0.9]]], dtype=np.float32),
                "cross_dissolve",
                12.5 / 24.0,
                space="sRGB",
            )[0, 0, 0]
            a_resampled_blend = cut_transitions.blend_frame(
                np.array([[[0.25, 0.0, 0.0]]], dtype=np.float32),
                np.array([[[0.0, 0.0, 0.9]]], dtype=np.float32),
                "cross_dissolve",
                12.5 / 24.0,
                space="sRGB",
            )[0, 0, 0]
            red_24 = float(decoded[24][:, :, 0].mean())
            self.assertLess(abs(red_24 - float(a_resampled_blend)), abs(red_24 - float(a_edge_blend)))

            # Check frame 30 (6th frame into B, t=18.5/24): resampled 24fps handle is src 15 (0.43),
            # whereas raw 1:1 offset would be src 18 (0.61).
            red_30 = float(decoded[30][:, :, 0].mean())
            expected_30_resampled = float(
                cut_transitions.blend_frame(
                    np.array([[[0.43, 0.0, 0.0]]], dtype=np.float32),
                    np.array([[[0.0, 0.0, 0.9]]], dtype=np.float32),
                    "cross_dissolve",
                    18.5 / 24.0,
                    space="sRGB",
                )[0, 0, 0]
            )
            expected_30_raw = float(
                cut_transitions.blend_frame(
                    np.array([[[0.61, 0.0, 0.0]]], dtype=np.float32),
                    np.array([[[0.0, 0.0, 0.9]]], dtype=np.float32),
                    "cross_dissolve",
                    18.5 / 24.0,
                    space="sRGB",
                )[0, 0, 0]
            )
            self.assertLess(abs(red_30 - expected_30_resampled), abs(red_30 - expected_30_raw))

    def test_track_output_build_decodes_trim_handles_and_falls_back_cleanly(self):
        try:
            import av
            import numpy as np
            import torch
            from h3_continuity import media, track_output
        except ImportError:
            self.skipTest("ComfyUI/torch/av runtime not installed")

        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            # Clip A (24 frames): visible 0..11 are dark gray (0.15), post-roll 12..23 are bright gray (0.85)
            img_a = torch.full((24, 32, 32, 3), 0.15, dtype=torch.float32)
            img_a[12:] = 0.85
            media.write_segment_video(os.path.join(tmp, "a.mp4"), img_a, fps=24, crf=10)

            # Clip B (24 frames): pre-roll 0..11 are bright gray (0.85), visible 12..23 are dark gray (0.15)
            img_b = torch.full((24, 32, 32, 3), 0.15, dtype=torch.float32)
            img_b[:12] = 0.85
            media.write_segment_video(os.path.join(tmp, "b.mp4"), img_b, fps=24, crf=10)

            def _make_parsed(with_handles):
                if with_handles:
                    boxes = [
                        {"id": "A", "track": "v1", "start": 0, "frames": 24, "exact": True, "cut": True, "trim_out": 12, "prompt": "Shot A"},
                        {"id": "B", "track": "v1", "start": 12, "frames": 24, "exact": True, "cut": True, "trim_in": 12, "prompt": "Shot B"},
                    ]
                    reqs = [track_output.tracks.FEATURE, cut_transitions.FEATURE, "clip-edits-1"]
                else:
                    boxes = [
                        {"id": "A", "track": "v1", "start": 0, "frames": 12, "exact": True, "cut": True, "prompt": "Shot A"},
                        {"id": "B", "track": "v1", "start": 12, "frames": 12, "exact": True, "cut": True, "prompt": "Shot B"},
                    ]
                    reqs = [track_output.tracks.FEATURE, cut_transitions.FEATURE]
                raw = {
                    "version": 1,
                    "requires": reqs,
                    "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                    "boxes": boxes,
                    "cut_transitions": [{"before": "B", "type": "cross_dissolve", "frames": 8}],
                }
                return _timeline_mod.parse(json.dumps(raw))

            manifest = {
                "segments": [
                    {
                        "index": 1,
                        "stem": "a",
                        "frames": 24,
                        "context_frames": 0,
                        "timeline": {"box": "A"},
                        "video": {"file": "a.mp4", "fps": 24, "frames": 24},
                    },
                    {
                        "index": 2,
                        "stem": "b",
                        "frames": 24,
                        "context_frames": 0,
                        "timeline": {"box": "B"},
                        "video": {"file": "b.mp4", "fps": 24, "frames": 24},
                    },
                ]
            }

            # 1) With real trim handles baked into clip stacks (no has_clip_edits mock needed)
            rec_handles, note = track_output.build(tmp, "seq_handles", _make_parsed(True), manifest, 10, "full")
            self.assertIsNotNone(rec_handles, note)
            with av.open(os.path.join(tmp, rec_handles["file"])) as c:
                frames_h = [
                    f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                    for f in c.decode(video=0)
                ]
            self.assertEqual(len(frames_h), 24)
            # Frame 11 (last frame of A, blended with B pre-roll handle = 0.85 vs frozen b_edge = 0.15)
            self.assertGreater(float(frames_h[11][:, :, 1].mean()), 0.5)
            # Frame 12 (first frame of B, blended with A post-roll handle = 0.85 vs frozen a_edge = 0.15)
            self.assertGreater(float(frames_h[12][:, :, 0].mean()), 0.5)

            # 2) Zero-handle fallback (A and B have only 12 frames total, trim_in=0)
            media.write_segment_video(os.path.join(tmp, "a_no.mp4"), img_a[:12], fps=24, crf=10)
            media.write_segment_video(os.path.join(tmp, "b_no.mp4"), img_b[12:], fps=24, crf=10)
            manifest_no = {
                "segments": [
                    {
                        "index": 1,
                        "stem": "a_no",
                        "frames": 12,
                        "context_frames": 0,
                        "timeline": {"box": "A"},
                        "video": {"file": "a_no.mp4", "fps": 24, "frames": 12},
                    },
                    {
                        "index": 2,
                        "stem": "b_no",
                        "frames": 12,
                        "context_frames": 0,
                        "timeline": {"box": "B"},
                        "video": {"file": "b_no.mp4", "fps": 24, "frames": 12},
                    },
                ]
            }
            rec_no, note_no = track_output.build(tmp, "seq_no_handles", _make_parsed(False), manifest_no, 10, "full")
            self.assertIsNotNone(rec_no, note_no)
            with av.open(os.path.join(tmp, rec_no["file"])) as c:
                frames_no = [
                    f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                    for f in c.decode(video=0)
                ]
            self.assertEqual(len(frames_no), 24)
            # Falls back cleanly to edge frames (0.15 red / 0.15 green)
            self.assertLess(float(frames_no[11][:, :, 1].mean()), 0.25)
            self.assertLess(float(frames_no[12][:, :, 0].mean()), 0.25)

    def test_build_full_video_60fps_scales_preroll_and_postroll_handles(self):
        try:
            import av
            import numpy as np
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch/av not installed")

        with tempfile.TemporaryDirectory() as tmp:
            # 1) 60fps clip A (dark 0.15) -> 24fps clip B with 12-frame pre-roll:
            #    src 0..8 are dark (0.15), src 9..11 are bright (0.85), visible 12..23 are bright (0.85).
            clip_a60 = os.path.join(tmp, "a_60.mp4")
            clip_b24 = os.path.join(tmp, "b_24.mp4")
            out_pre = os.path.join(tmp, "out_60_pre.mp4")

            img_a60 = torch.full((30, 32, 32, 3), 0.15, dtype=torch.float32)
            media.write_segment_video(clip_a60, img_a60, fps=60, crf=10)

            img_b24 = torch.full((24, 32, 32, 3), 0.15, dtype=torch.float32)
            img_b24[9:] = 0.85
            media.write_segment_video(clip_b24, img_b24, fps=24, crf=10)

            # 12 frames at 24fps -> 30 output frames at 60fps (15 on A, 15 on B)
            tr = [None, {"type": "cross_dissolve", "frames": 12, "direction": "left"}]
            report_pre = {}
            media.build_full_video(
                out_pre,
                [(clip_a60, 0, 30), (clip_b24, 12, 12)],
                None,
                crf=10,
                transitions=tr,
                report=report_pre,
            )
            self.assertEqual(report_pre["applied_transitions"], 1)
            with av.open(out_pre) as c:
                dec_pre = [
                    f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                    for f in c.decode(video=0)
                ]
            self.assertEqual(len(dec_pre), 60)

            # Output frame 25 is k=10 of A's 15-frame transition tail (t=10.5/30):
            # scaled B pre-roll idx = 12 + floor((-4.5) * 2/5) = 10 (bright 0.85),
            # whereas naive 1:1 offset (12 - 15 + 10 = 7) would read src 7 (dark 0.15).
            luma_25 = float(dec_pre[25].mean())
            exp_25_scaled = float(
                cut_transitions.blend_frame(
                    np.full((1, 1, 3), 0.15, dtype=np.float32),
                    np.full((1, 1, 3), 0.85, dtype=np.float32),
                    "cross_dissolve",
                    10.5 / 30.0,
                    space="sRGB",
                ).mean()
            )
            exp_25_raw = 0.15
            self.assertLess(abs(luma_25 - exp_25_scaled), abs(luma_25 - exp_25_raw))
            self.assertGreater(luma_25, 0.40)

            # 2) 24fps clip A with 12-frame post-roll (src 12..17 bright 0.85, src 18..23 dark 0.15) -> 60fps clip B (dark 0.15)
            clip_a24 = os.path.join(tmp, "a_24.mp4")
            clip_b60 = os.path.join(tmp, "b_60.mp4")
            out_post = os.path.join(tmp, "out_60_post.mp4")

            img_a24 = torch.full((24, 32, 32, 3), 0.15, dtype=torch.float32)
            img_a24[12:18] = 0.85
            media.write_segment_video(clip_a24, img_a24, fps=24, crf=10)

            img_b60 = torch.full((30, 32, 32, 3), 0.15, dtype=torch.float32)
            media.write_segment_video(clip_b60, img_b60, fps=60, crf=10)

            report_post = {}
            media.build_full_video(
                out_post,
                [(clip_a24, 0, 12), (clip_b60, 0, 30)],
                None,
                crf=10,
                transitions=tr,
                report=report_post,
            )
            self.assertEqual(report_post["applied_transitions"], 1)
            with av.open(out_post) as c:
                dec_post = [
                    f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                    for f in c.decode(video=0)
                ]
            self.assertEqual(len(dec_post), 60)

            # Frame 38 is j=8 into B's 15-frame half (t=23.5/30): scaled A post-roll idx = 12 + floor(8.5 * 2/5) = 15 (0.85),
            # whereas naive 1:1 offset would read src 20 (0.15).
            luma_38 = float(dec_post[38].mean())
            exp_38_scaled = float(
                cut_transitions.blend_frame(
                    np.full((1, 1, 3), 0.85, dtype=np.float32),
                    np.full((1, 1, 3), 0.15, dtype=np.float32),
                    "cross_dissolve",
                    23.5 / 30.0,
                    space="sRGB",
                ).mean()
            )
            exp_38_raw = 0.15
            self.assertLess(abs(luma_38 - exp_38_scaled), abs(luma_38 - exp_38_raw))
            self.assertGreater(luma_38, 0.30)

    def test_generated_audio_skips_cut_audio_across_ai_bridges(self):
        try:
            import torch
        except ImportError:
            self.skipTest("torch not installed")

        import types
        from unittest import mock

        saved_modules = {}
        injected = []
        loaded_nodes_with_stubs = False
        if "h3_continuity.nodes" not in sys.modules and not _HAS_COMFY_RUNTIME:
            # Provide minimal ComfyUI module stubs so nodes._generated_audio can be exercised without ComfyUI.
            fp = types.ModuleType("folder_paths")
            fp.get_output_directory = lambda: tempfile.gettempdir()
            fp.get_input_directory = lambda: tempfile.gettempdir()
            comfy_api = types.ModuleType("comfy_api")
            comfy_api.__path__ = []
            comfy_latest = types.ModuleType("comfy_api.latest")
            comfy_latest.__path__ = []
            comfy_io = types.ModuleType("comfy_api.latest.io")
            comfy_ui = types.ModuleType("comfy_api.latest.ui")

            class _StubCustom:
                def __init__(self, name):
                    self.name = name

                def Input(self, *args, **kwargs):
                    return (self.name, args, kwargs)

                def Output(self, *args, **kwargs):
                    return (self.name, args, kwargs)

            class _StubNode:
                pass

            comfy_io.Custom = _StubCustom
            comfy_io.ComfyNode = _StubNode
            comfy_io.NodeOutput = object
            comfy_io.Schema = object
            comfy_io.__getattr__ = lambda name: _StubCustom(name)
            comfy_latest.io = comfy_io
            comfy_latest.ui = comfy_ui
            comfy_api.latest = comfy_latest
            comfy_mod = types.ModuleType("comfy")
            comfy_mod.__path__ = []
            comfy_mm = types.ModuleType("comfy.model_management")
            comfy_mm.processing_interrupted = lambda: False
            comfy_nt = types.ModuleType("comfy.nested_tensor")
            comfy_nt.NestedTensor = type("NestedTensor", (), {})
            comfy_mod.model_management = comfy_mm
            comfy_mod.nested_tensor = comfy_nt
            comfy_extras = types.ModuleType("comfy_extras")
            comfy_extras.__path__ = []
            comfy_extras_audio = types.ModuleType("comfy_extras.nodes_audio")
            comfy_extras_audio.load = lambda *_a, **_kw: None
            comfy_extras.nodes_audio = comfy_extras_audio
            for name, mod in [
                ("folder_paths", fp),
                ("comfy_api", comfy_api),
                ("comfy_api.latest", comfy_latest),
                ("comfy_api.latest.io", comfy_io),
                ("comfy_api.latest.ui", comfy_ui),
                ("comfy", comfy_mod),
                ("comfy.model_management", comfy_mm),
                ("comfy.nested_tensor", comfy_nt),
                ("comfy_extras", comfy_extras),
                ("comfy_extras.nodes_audio", comfy_extras_audio),
            ]:
                if name in sys.modules:
                    saved_modules[name] = sys.modules[name]
                else:
                    injected.append(name)
                sys.modules[name] = mod
            loaded_nodes_with_stubs = True
        try:
            from h3_continuity import nodes
        finally:
            if loaded_nodes_with_stubs:
                sys.modules.pop("h3_continuity.nodes", None)
            for name in injected:
                sys.modules.pop(name, None)
            sys.modules.update(saved_modules)

        sr = 24000
        wave_a = torch.ones((2, sr * 2), dtype=torch.float32)
        wave_b = -torch.ones((2, sr * 2), dtype=torch.float32)
        wave_br = torch.full((2, sr), 0.5, dtype=torch.float32)
        entry_a = {"stem": "seg_a", "frames": 48, "context_frames": 0, "audio_sample_rate": sr, "timeline": {"box": "b1"}}
        entry_b = {"stem": "seg_b", "frames": 48, "context_frames": 0, "audio_sample_rate": sr, "timeline": {"box": "b2"}}
        entry_inserted = {"stem": "br_ins", "box": "b2", "frames": 24, "context_frames": 0, "audio_sample_rate": sr, "timeline": {"mode": "insert"}}
        entry_edit = {
            "stem": "br_edit",
            "box": "b2",
            "frames": 20,
            "context_frames": 0,
            "audio_sample_rate": sr,
            "timeline": {"mode": "edit", "left": 10, "right": 10, "audio_mode": "keep_original"},
        }
        timeline = SimpleNamespace(
            boxes=[SimpleNamespace(id="b1"), SimpleNamespace(id="b2")],
            cut_transitions=[{"before": "b2", "type": "none", "frames": 0, "audio_offset": -12, "audio_crossfade": 4}],
        )
        wave_map = {"seg_a": wave_a, "seg_b": wave_b, "br_ins": wave_br, "br_edit": wave_br}

        captured = []

        def _fake_assemble(items, loop_wrap=False, cut_audio=None):
            captured.append(cut_audio)
            return torch.zeros((2, sr)), sr

        with mock.patch.object(nodes.store, "load_waveform", side_effect=lambda _f, e: wave_map[e["stem"]]), \
             mock.patch.object(nodes.media, "assemble_entry_audio", side_effect=_fake_assemble):
            # 1) Plain cut without bridge -> attaches cut_audio to b2
            nodes._generated_audio("/tmp", [(entry_a, 0, 48, False), (entry_b, 0, 48, False)], timeline=timeline)
            self.assertEqual(len(captured), 1)
            self.assertIsNotNone(captured[-1])
            self.assertEqual(captured[-1][1], {"offset_frames": -12, "crossfade_frames": 4})

            # 2) Inserted AI bridge between b1 and b2 -> never attaches cut_audio
            nodes._generated_audio(
                "/tmp",
                [(entry_a, 0, 48, False), (entry_inserted, 0, 24, True), (entry_b, 0, 48, False)],
                timeline=timeline,
            )
            self.assertIsNone(captured[-1])

            # 3) Expanded keep_original edit bridge between b1 and b2 -> never attaches cut_audio
            nodes._generated_audio(
                "/tmp",
                [(entry_a, 0, 38, False), (entry_edit, 0, 20, False), (entry_b, 10, 38, False)],
                manifest={"segments": [entry_a, entry_b]},
                timeline=timeline,
            )
            self.assertIsNone(captured[-1])

            # 4) Active bridge declared in timeline.all_bridges (even without a spliced entry) -> skips cut_audio
            tl_active_br = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1"), SimpleNamespace(id="b2")],
                all_bridges=[{"before": "b2", "mode": "edit"}],
                cut_transitions=timeline.cut_transitions,
            )
            nodes._generated_audio("/tmp", [(entry_a, 0, 48, False), (entry_b, 0, 48, False)], timeline=tl_active_br)
            self.assertIsNone(captured[-1])

            # 5) Bypassed bridge in timeline.all_bridges -> still attaches cut_audio
            tl_bypassed_br = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1"), SimpleNamespace(id="b2")],
                all_bridges=[{"before": "b2", "mode": "edit", "bypass": True}],
                cut_transitions=timeline.cut_transitions,
            )
            nodes._generated_audio("/tmp", [(entry_a, 0, 48, False), (entry_b, 0, 48, False)], timeline=tl_bypassed_br)
            self.assertIsNotNone(captured[-1])
            self.assertEqual(captured[-1][1], {"offset_frames": -12, "crossfade_frames": 4})

    def test_assemble_audio_real_end_when_short_clip_consumed_by_head_def(self):
        try:
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        from unittest import mock

        sr = 24000
        # Clip B has 12 visible frames (orig_starts[1]=2.0s=48000, orig_ends[1]=2.5s=60000) and zero head handle,
        # so its -12f J-cut clamps to 0. B's waveform is only 2000 samples (< 12000), leaving [50000, 60000) silent.
        a = torch.full((2, sr * 2), 0.5, dtype=torch.float32)
        b_short = torch.full((2, 2000), 0.8, dtype=torch.float32)
        c = torch.full((2, sr * 2), -0.6, dtype=torch.float32)
        parts = [
            (48, 0, a, sr, None, None),
            (12, 0, b_short, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
            (48, 0, c, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
        ]
        out, out_sr = media.assemble_audio(parts, crossfade_seconds=0.0)
        self.assertEqual(out_sr, sr)
        self.assertEqual(out.shape, (2, int(4.5 * sr)))
        # B wrote 2000 samples at [48000, 50000), then [50000, 60000) stays silent (short-waveform deficit).
        self.assertGreater(float(out[0, 48500]), 0.7)
        self.assertEqual(float(out[0, 50000:60000].abs().max()), 0.0)

        # When Clip C is silent (None), real_end must be seg_s + avail_main (50000), not seg_e (60000).
        parts_silent_next = [
            (48, 0, a, sr, None, None),
            (12, 0, b_short, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
            (48, 0, None, None, None, {"offset_frames": -12, "crossfade_frames": 0}),
        ]
        taper_ends = []
        orig_taper = media._taper_tail

        def _spy_taper(buf, end, rate):
            taper_ends.append(end)
            return orig_taper(buf, end, rate)

        with mock.patch.object(media, "_taper_tail", side_effect=_spy_taper):
            out_silent_next, _ = media.assemble_audio(parts_silent_next, crossfade_seconds=0.01)
        self.assertEqual(out_silent_next.shape, (2, int(4.5 * sr)))
        self.assertEqual(float(out_silent_next[0, 50000:].abs().max()), 0.0)
        self.assertLess(abs(float(out_silent_next[0, 49999])), 0.1)
        self.assertTrue(taper_ends)
        self.assertTrue(all(end == 50000 for end in taper_ends), f"unexpected taper ends: {taper_ends}")

    def test_stack_baked_trim_handles_single_and_multitrack_jl_audio_and_patch_dissolve(self):
        try:
            import av
            import numpy as np
            import torch
            from h3_continuity import media, nodes, stacks, store, timing, track_output
        except ImportError:
            self.skipTest("ComfyUI/torch/av runtime not installed")

        # 1) Verify handle margin capping at MAX_AUDIO_RANGE_PAD and zeroing for freeze/retime.
        self.assertEqual(
            stacks._trim_handle_margins(200, 220, 400, freeze=None, retimed=False),
            (cut_transitions.MAX_AUDIO_RANGE_PAD, cut_transitions.MAX_AUDIO_RANGE_PAD),
        )
        self.assertEqual(
            stacks._trim_handle_margins(24, 48, 72, freeze={"source_frame": 0, "frames": 48}, retimed=False),
            (0, 0),
        )
        self.assertEqual(
            stacks._trim_handle_margins(24, 48, 72, freeze=None, retimed=True),
            (0, 0),
        )

        sr = 24000
        spf = timing.sample_at_frame(1, sr)
        with tempfile.TemporaryDirectory() as tmp:
            # Clip A (24f, trimmed to [0, 12)): visible 0..11 dark (0.15), tail handle 12..23 bright (0.85), audio 0.2
            img_a = torch.full((24, 32, 32, 3), 0.15, dtype=torch.float32)
            img_a[12:] = 0.85
            media.write_segment_video(os.path.join(tmp, "seg_a.mp4"), img_a, fps=24, crf=10)
            wave_a = torch.full((2, timing.sample_at_frame(24, sr)), 0.2, dtype=torch.float32)
            entry_a = {
                "index": 1,
                "stem": "seg_a",
                "frames": 24,
                "context_frames": 0,
                "played": 24,
                "created": "2026-12-01T10:00:00",
                "audio_sample_rate": sr,
                "timeline": {"box": "A"},
                "video": {"file": "seg_a.mp4", "fps": 24, "frames": 24},
            }
            store.save_segment(tmp, entry_a, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1), wave_a)

            # Clip B (24f, trimmed to [12, 24)): base is dark (0.15), active patch covers [0, 14) with bright green (0.9)
            # and regenerated audio (0.8) across the head handle so the transition must show patched pixels & audio.
            img_b = torch.full((24, 32, 32, 3), 0.15, dtype=torch.float32)
            media.write_segment_video(os.path.join(tmp, "seg_b.mp4"), img_b, fps=24, crf=10)
            wave_b = torch.full((2, timing.sample_at_frame(24, sr)), 0.4, dtype=torch.float32)
            entry_b = {
                "index": 2,
                "stem": "seg_b",
                "frames": 24,
                "context_frames": 0,
                "played": 24,
                "created": "2026-12-01T10:01:00",
                "audio_sample_rate": sr,
                "timeline": {"box": "B"},
                "video": {"file": "seg_b.mp4", "fps": 24, "frames": 24},
            }
            store.save_segment(tmp, entry_b, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1), wave_b)

            patch_img = torch.zeros((24, 32, 32, 3), dtype=torch.float32)
            patch_img[:, :, :, 1] = 0.90  # bright green across handle + first visible frames
            media.write_segment_video(os.path.join(tmp, "patch_p1.mp4"), patch_img, fps=24, crf=10)
            patch_wave = torch.full((2, timing.sample_at_frame(24, sr)), 0.8, dtype=torch.float32)
            patch_entry = {
                "patch": "p1",
                "stem": "patch_p1",
                "frames": 24,
                "context_frames": 0,
                "played": 24,
                "base_take": entry_b["created"],
                "created": "2026-12-01T10:02:00",
                "audio_sample_rate": sr,
                "video": {"file": "patch_p1.mp4", "fps": 24, "frames": 24},
            }
            store.save_segment(tmp, patch_entry, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1), patch_wave)

            raw_single = {
                "version": 1,
                "requires": [cut_transitions.FEATURE, "clip-edits-1"],
                "boxes": [
                    {"id": "A", "frames": 24, "exact": True, "cut": True, "trim_out": 12, "prompt": "Shot A"},
                    {
                        "id": "B",
                        "frames": 24,
                        "exact": True,
                        "cut": True,
                        "trim_in": 12,
                        "prompt": "Shot B",
                        "patches": [
                            {
                                "id": "p1",
                                "kind": "ai_chunk",
                                "in_frame": 0,
                                "out_frame": 14,
                                "audio_mode": "regenerate",
                                "prompt": "Patched B",
                            }
                        ],
                    },
                ],
                "cut_transitions": [
                    {
                        "before": "B",
                        "type": "cross_dissolve",
                        "frames": 8,
                        "audio_offset": -6,
                        "audio_crossfade": 4,
                    }
                ],
            }
            parsed_single = _timeline_mod.parse(json.dumps(raw_single))
            manifest = {"segments": [entry_a, entry_b], "patches": [patch_entry]}

            # Build stacks via substitute and verify handle metadata + visible played length.
            view, _ = stacks.substitute(tmp, parsed_single, manifest, 2, crf=10)
            st_a, st_b = view["segments"]
            self.assertIn("stack", st_a)
            self.assertIn("stack", st_b)
            self.assertEqual(st_a["played"], 12)
            self.assertEqual(st_a["trim_head_handle"], 0)
            self.assertEqual(st_a["trim_tail_handle"], 12)
            self.assertEqual(st_a["video"]["frames"], 24)
            self.assertEqual(st_b["played"], 12)
            self.assertEqual(st_b["trim_head_handle"], 12)
            self.assertEqual(st_b["trim_tail_handle"], 0)
            self.assertEqual(st_b["video"]["frames"], 24)

            # Single-track ordered_parts + audio + video export
            parts = nodes.ordered_parts(view, timeline=parsed_single)
            self.assertEqual(parts[0][1], 0)
            self.assertEqual(parts[0][2], 12)
            self.assertEqual(parts[1][1], 12)
            self.assertEqual(parts[1][2], 12)

            gen_audio = nodes._generated_audio(tmp, parts, manifest=view, timeline=parsed_single)
            self.assertIsNotNone(gen_audio)
            out_wave, out_sr = gen_audio
            self.assertEqual(out_sr, sr)
            self.assertEqual(out_wave.shape[1], timing.sample_at_frame(24, sr))
            # J-cut (-6f, crossfade 4f): cut shifts to frame 6; at frame 9 (3f before video cut), B's patched handle (0.8) plays!
            self.assertAlmostEqual(float(out_wave[0, 9 * spf]), 0.8, delta=0.05)
            # Early in A (frame 2), A's audio (0.2) plays cleanly.
            self.assertAlmostEqual(float(out_wave[0, 2 * spf]), 0.2, delta=0.05)

            # Single-track visual dissolve: frame 11 blends A (0.15) with B's patched pre-cut handle (green 0.90)
            out_mp4 = os.path.join(tmp, "single_full.mp4")
            media.build_full_video(
                out_mp4,
                nodes._video_windows(tmp, parts),
                gen_audio,
                10,
                transitions=nodes._video_transitions(parts, parsed_single),
            )
            with av.open(out_mp4) as c:
                single_frames = [
                    f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                    for f in c.decode(video=0)
                ]
            self.assertEqual(len(single_frames), 24)
            # Frame 11 blends A (0.15) with B's patched green handle (0.90 green, 0.0 red) -> green >> red
            self.assertGreater(float(single_frames[11][:, :, 1].mean()), 0.45)
            self.assertGreater(
                float(single_frames[11][:, :, 1].mean()) - float(single_frames[11][:, :, 0].mean()),
                0.25,
            )
            # Frame 12 blends A's post-cut handle (0.85 red/blue) with B's patched frame 12 (0.90 green)
            self.assertGreater(float(single_frames[12][:, :, 0].mean()), 0.35)

            # Multi-track export with same trimmed stacked clips & J-cut audio
            raw_mt = {
                "version": 1,
                "requires": [track_output.tracks.FEATURE, cut_transitions.FEATURE, "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [
                    {**raw_single["boxes"][0], "track": "v1", "start": 0},
                    {**raw_single["boxes"][1], "track": "v1", "start": 12},
                ],
                "cut_transitions": raw_single["cut_transitions"],
            }
            parsed_mt = _timeline_mod.parse(json.dumps(raw_mt))
            rec_mt, note_mt = track_output.build(tmp, "mt_patched", parsed_mt, manifest, 10, "full")
            self.assertIsNotNone(rec_mt, note_mt)
            with av.open(os.path.join(tmp, rec_mt["file"])) as c:
                mt_frames = [
                    f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                    for f in c.decode(video=0)
                ]
            self.assertEqual(len(mt_frames), 24)
            self.assertGreater(float(mt_frames[11][:, :, 1].mean()), 0.45)
            self.assertGreater(float(mt_frames[12][:, :, 0].mean()), 0.35)

            # Legacy stack entry without trim_head_handle / trim_tail_handle defaults cleanly to 0
            legacy_stack = {"index": 2, "stack": "B", "played": 12, "frames": 12, "context_frames": 0, "timeline": {"box": "B"}}
            self.assertEqual(track_output._trim_offset(parsed_mt, {"B": legacy_stack}, "B"), 0)
            legacy_parts = nodes.ordered_parts({"segments": [st_a, legacy_stack]}, timeline=parsed_single)
            self.assertEqual(legacy_parts[1][1], 0)
            self.assertEqual(legacy_parts[1][2], 12)


if __name__ == "__main__":
    unittest.main()
