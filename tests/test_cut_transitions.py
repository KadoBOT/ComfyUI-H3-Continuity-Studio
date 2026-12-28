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

        # Untrimmed cut (zero handles on both sides) clamps crossfade to 0 instead of padding silence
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

        # Partial handles bound crossfade width to remaining real handle samples
        spec_partial = cut_transitions.resolve_audio_cut(
            offset_frames=0,
            crossfade_frames=6,
            prev_visible_samples=48000,
            curr_visible_samples=48000,
            prev_tail_handle_samples=500,
            curr_head_handle_samples=700,
            sample_rate=24000,
            fps=24.0,
        )
        self.assertEqual(spec_partial["fade_samples"], 1200)
        self.assertEqual(spec_partial["fade_left_samples"], 700)
        self.assertEqual(spec_partial["fade_right_samples"], 500)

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
        # Distinct monotonic ramps so any sample shift immediately fails lip-sync assertions
        a_base = torch.linspace(0.1, 0.4, sr * 2, dtype=torch.float32).repeat(2, 1)
        a_with_tail = torch.linspace(0.1, 0.55, sr * 3, dtype=torch.float32).repeat(2, 1)
        b_no_handle = torch.linspace(-0.2, -0.8, sr * 2, dtype=torch.float32).repeat(2, 1)
        b_with_handle = torch.linspace(-0.05, -0.8, sr * 3, dtype=torch.float32).repeat(2, 1)

        # 1) J-cut (-12f) WITH head handle (24f = 1.0s): boundary shifts to 1.5s, orig_starts[1] stays synced to b[:, locals_[1]]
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

        # 2) J-cut (-12f) with ZERO head handle: must NOT shift clip B early or zero-pad its tail
        out_zero_j, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (48, 0, b_no_handle, sr, None, {"offset_frames": -12, "crossfade_frames": 0}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_zero_j.shape, (2, sr * 4))
        self.assertAlmostEqual(float(out_zero_j[0, orig_start_b]), float(b_no_handle[0, 0]), places=5)
        self.assertAlmostEqual(float(out_zero_j[0, orig_start_b + sr]), float(b_no_handle[0, sr]), places=5)
        self.assertAlmostEqual(float(out_zero_j[0, -1]), float(b_no_handle[0, -1]), places=5)

        # 3) J-cut (-12f) with ZERO head handle AND crossfade (6f): clamped to 0 (no zero-padded dip at orig_start_b)
        out_zero_j_xf, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (48, 0, b_no_handle, sr, None, {"offset_frames": -12, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_zero_j_xf.shape, (2, sr * 4))
        self.assertAlmostEqual(float(out_zero_j_xf[0, orig_start_b - 1]), float(a_base[0, -1]), places=5)
        self.assertAlmostEqual(float(out_zero_j_xf[0, orig_start_b]), float(b_no_handle[0, 0]), places=5)
        self.assertAlmostEqual(float(out_zero_j_xf[0, orig_start_b + sr]), float(b_no_handle[0, sr]), places=5)
        self.assertAlmostEqual(float(out_zero_j_xf[0, -1]), float(b_no_handle[0, -1]), places=5)

        # 4) L-cut (+12f) WITH tail handle (24f = 1.0s): A trails to 2.5s, B enters in sync at 2.5s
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

        # 5) L-cut (+12f) with ZERO tail handle: clamps cleanly without dead silence and preserves clip B sync at orig_starts[1]
        out_zero_l, _ = media.assemble_audio(
            [
                (48, 0, a_base, sr, None, None),
                (48, 0, b_no_handle, sr, None, {"offset_frames": 12, "crossfade_frames": 0}),
            ],
            crossfade_seconds=0.0,
        )
        self.assertEqual(out_zero_l.shape, (2, sr * 4))
        self.assertAlmostEqual(float(out_zero_l[0, orig_start_b]), float(b_no_handle[0, 0]), places=5)
        self.assertAlmostEqual(float(out_zero_l[0, -1]), float(b_no_handle[0, -1]), places=5)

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
            import torch
            from h3_continuity import media
        except ImportError:
            self.skipTest("torch not installed")

        sr = 24000
        orig_start_b = sr * 2
        # Same-polarity constant signal with zero handles: must NOT dip by 6.02 dB into zero-padded silence
        a_pos = torch.ones((2, sr * 2), dtype=torch.float32)
        b_pos = torch.ones((2, sr * 2), dtype=torch.float32)
        out_same, _ = media.assemble_audio(
            [
                (48, 0, a_pos, sr, None, None),
                (48, 0, b_pos, sr, None, {"offset_frames": 0, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.01,
        )
        window = out_same[0, orig_start_b - 4000 : orig_start_b + 4000]
        self.assertGreater(float(window.min()), 0.999)

        # Opposite-polarity full-scale signals with zero handles: clamped fade falls back to _declick_cut
        b_neg = -torch.ones((2, sr * 2), dtype=torch.float32)
        out_opp, _ = media.assemble_audio(
            [
                (48, 0, a_pos, sr, None, None),
                (48, 0, b_neg, sr, None, {"offset_frames": 0, "crossfade_frames": 6}),
            ],
            crossfade_seconds=0.01,
        )
        step_jump = abs(float(out_opp[0, orig_start_b]) - float(out_opp[0, orig_start_b - 1]))
        self.assertLess(step_jump, 0.1)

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

            def _make_parsed(trim_in_b):
                raw = {
                    "version": 1,
                    "requires": [track_output.tracks.FEATURE, cut_transitions.FEATURE],
                    "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                    "boxes": [
                        {"id": "A", "track": "v1", "start": 0, "frames": 12, "exact": True, "cut": True, "prompt": "Shot A"},
                        {"id": "B", "track": "v1", "start": 12, "frames": 12, "exact": True, "cut": True, "prompt": "Shot B"},
                    ],
                    "cut_transitions": [{"before": "B", "type": "cross_dissolve", "frames": 8}],
                }
                parsed = _timeline_mod.parse(json.dumps(raw))
                parsed.trim_in = [0, trim_in_b]
                return parsed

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

            # 1) With real trim handles (A has 12f post-roll at 0.85 red, B has 12f pre-roll at 0.85 green)
            with mock.patch.object(track_output.stacks, "has_clip_edits", return_value=False):
                rec_handles, note = track_output.build(tmp, "seq_handles", _make_parsed(12), manifest, 10, "full")
            self.assertIsNotNone(rec_handles, note)
            with av.open(os.path.join(tmp, rec_handles["file"])) as c:
                frames_h = [
                    f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                    for f in c.decode(video=0)
                ]
            self.assertEqual(len(frames_h), 24)
            # Frame 11 (last frame of A, blended with B pre-roll handle = 0.85 green vs frozen b_edge = 0.15 green)
            self.assertGreater(float(frames_h[11][:, :, 1].mean()), 0.5)
            # Frame 12 (first frame of B, blended with A post-roll handle = 0.85 red vs frozen a_edge = 0.15 red)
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
            rec_no, note_no = track_output.build(tmp, "seq_no_handles", _make_parsed(0), manifest_no, 10, "full")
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


if __name__ == "__main__":
    unittest.main()
