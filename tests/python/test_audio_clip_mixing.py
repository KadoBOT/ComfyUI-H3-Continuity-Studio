import json
import math
import unittest

from h3_continuity import delivery

try:
    from h3_continuity import timeline
    _HAS_TIMELINE = True
except ImportError:
    timeline = None
    _HAS_TIMELINE = False


def _make_timeline(audio_clips=None, requires=None):
    data = {
        "version": 1,
        "boxes": [
            {"id": "b1", "frames": 96, "prompt": "Scene 1", "seed": 1, "exact": True},
        ],
    }
    if audio_clips is not None:
        data["audio_clips"] = audio_clips
    if requires is not None:
        data["requires"] = requires
    return data


def _clip(slot="audio4", **overrides):
    base = {
        "slot": slot,
        "file": {"filename": f"{slot}.wav", "subfolder": "h3_audio", "type": "input"},
        "start": 0.0,
        "source_start": 0.0,
        "duration": 4.0,
        "source_duration": 10.0,
        "in_full_video": True,
    }
    base.update(overrides)
    return base


@unittest.skipUnless(_HAS_TIMELINE, "torch/numpy not installed in host test env")
class AudioClipMixSchemaTests(unittest.TestCase):
    def test_legacy_timeline_without_mix_fields_parses_and_preserves_fingerprint(self):
        legacy = _make_timeline(audio_clips=[_clip()])
        parsed_legacy = timeline.parse(json.dumps(legacy))
        self.assertEqual(len(parsed_legacy.audio_clips), 1)
        self.assertFalse(timeline.has_audio_mix(parsed_legacy.audio_clips[0]))

        # Explicitly supplying all default values does not require audio-mix-1
        explicit_defaults = _make_timeline(audio_clips=[
            _clip(gain_db=0.0, fade_in_sec=0.0, fade_out_sec=0.0, muted=False, solo=False)
        ])
        parsed_defaults = timeline.parse(json.dumps(explicit_defaults))
        self.assertFalse(timeline.has_audio_mix(parsed_defaults.audio_clips[0]))

        # Marked soundtrack payload stays identical with zero mix-key drift
        from h3_continuity import audio_tracks
        marked_legacy = audio_tracks.marked(parsed_legacy)
        marked_defaults = audio_tracks.marked(parsed_defaults)
        self.assertEqual(marked_legacy, marked_defaults)
        for key in ("gain_db", "fade_in_sec", "fade_out_sec", "muted", "solo", "volume_keyframes"):
            self.assertNotIn(key, marked_legacy[0])

        # Empty volume_keyframes does not require audio-mix-1 and is omitted from marked payload
        empty_kf = _make_timeline(audio_clips=[_clip(volume_keyframes=[])])
        parsed_empty = timeline.parse(json.dumps(empty_kf))
        self.assertFalse(timeline.has_audio_mix(parsed_empty.audio_clips[0]))
        marked_empty = audio_tracks.marked(parsed_empty)
        self.assertEqual(marked_legacy, marked_empty)
        self.assertNotIn("volume_keyframes", marked_empty[0])

    def test_non_default_mix_fields_require_audio_mix_1(self):
        for field_patch in (
            {"gain_db": -12.0},
            {"fade_in_sec": 0.5},
            {"fade_out_sec": 1.0},
            {"volume_keyframes": [{"t_sec": 1.0, "gain_db": -12.0}]},
            {"muted": True},
            {"solo": True},
        ):
            with self.subTest(patch=field_patch):
                bad = _make_timeline(audio_clips=[_clip(**field_patch)])
                with self.assertRaisesRegex(ValueError, "audio-mix-1"):
                    timeline.parse(json.dumps(bad))

                good = _make_timeline(audio_clips=[_clip(**field_patch)], requires=[timeline.AUDIO_MIX_FEATURE])
                parsed = timeline.parse(json.dumps(good))
                self.assertTrue(timeline.has_audio_mix(parsed.audio_clips[0]))

    def test_invalid_mix_field_values_are_rejected(self):
        invalid_cases = [
            ({"gain_db": -60.5}, "gain_db"),
            ({"gain_db": 24.5}, "gain_db"),
            ({"gain_db": True}, "gain_db"),
            ({"fade_in_sec": -0.1}, "fade_in_sec"),
            ({"fade_out_sec": -1.0}, "fade_out_sec"),
            ({"fade_in_sec": 2.5, "fade_out_sec": 2.0}, "must not exceed duration"),
            ({"volume_keyframes": "bad"}, "volume_keyframes must be a list"),
            ({"volume_keyframes": ["bad"]}, "must be objects"),
            ({"volume_keyframes": [{"t_sec": -0.1, "gain_db": 0.0}]}, "within \\[0, duration\\]"),
            ({"volume_keyframes": [{"t_sec": 4.5, "gain_db": 0.0}]}, "within \\[0, duration\\]"),
            ({"volume_keyframes": [{"t_sec": 2.0, "gain_db": 0.0}, {"t_sec": 1.0, "gain_db": -6.0}]}, "sorted by t_sec"),
            ({"volume_keyframes": [{"t_sec": 1.0, "gain_db": -61.0}]}, "gain_db must be between"),
            ({"volume_keyframes": [{"t_sec": 1.0, "gain_db": 25.0}]}, "gain_db must be between"),
            ({"volume_keyframes": [{"t_sec": True, "gain_db": 0.0}]}, "t_sec must be a number"),
            ({"volume_keyframes": [{"t_sec": 1.0, "gain_db": False}]}, "gain_db must be a number"),
            ({"muted": "yes"}, "muted"),
            ({"solo": 1}, "solo"),
        ]
        for patch, pattern in invalid_cases:
            with self.subTest(patch=patch):
                data = _make_timeline(audio_clips=[_clip(**patch)], requires=[timeline.AUDIO_MIX_FEATURE])
                with self.assertRaisesRegex(ValueError, pattern):
                    timeline.parse(json.dumps(data))


class AudioClipMixDeliveryMathTests(unittest.TestCase):
    def test_mute_and_solo_audibility_rules(self):
        c1 = _clip("audio4")
        c2 = _clip("audio5")
        self.assertTrue(delivery.is_audio_clip_audible(c1, [c1, c2]))
        self.assertTrue(delivery.is_audio_clip_audible(c2, [c1, c2]))

        # Individual mute
        c1["muted"] = True
        self.assertFalse(delivery.is_audio_clip_audible(c1, [c1, c2]))
        self.assertTrue(delivery.is_audio_clip_audible(c2, [c1, c2]))

        # Solo silences non-soloed tracks
        c1["muted"] = False
        c2["solo"] = True
        self.assertFalse(delivery.is_audio_clip_audible(c1, [c1, c2]))
        self.assertTrue(delivery.is_audio_clip_audible(c2, [c1, c2]))

        # Solo + Muted respects Muted
        c2["muted"] = True
        self.assertFalse(delivery.is_audio_clip_audible(c1, [c1, c2]))
        self.assertFalse(delivery.is_audio_clip_audible(c2, [c1, c2]))

    def test_fade_clamping_scales_proportionally(self):
        fin, fout = delivery.clamp_audio_fades(3.0, 3.0, 4.0)
        self.assertAlmostEqual(fin, 2.0, places=6)
        self.assertAlmostEqual(fout, 2.0, places=6)

        fin2, fout2 = delivery.clamp_audio_fades(1.0, 1.5, 4.0)
        self.assertAlmostEqual(fin2, 1.0, places=6)
        self.assertAlmostEqual(fout2, 1.5, places=6)

    def test_apply_clip_mix_envelope_gain_and_linear_ramps_pure_python(self):
        sr = 100  # 100 Hz -> 400 samples for 4.0 seconds
        wave = [[1.0] * (4 * sr)]
        mixed = delivery.apply_clip_mix_envelope(
            wave,
            sr,
            window_start_sec=0.0,
            clip_start_sec=0.0,
            clip_end_sec=4.0,
            gain_db=-12.0,
            fade_in_sec=1.0,
            fade_out_sec=1.0,
        )
        expected_gain = math.pow(10.0, -12.0 / 20.0)
        self.assertAlmostEqual(mixed[0][0], 0.0, places=5)
        self.assertAlmostEqual(mixed[0][50], expected_gain * 0.5, places=4)
        self.assertAlmostEqual(mixed[0][200], expected_gain, places=4)
        self.assertAlmostEqual(mixed[0][350], expected_gain * 0.5, places=4)
        self.assertAlmostEqual(mixed[0][399], expected_gain * 0.01, places=4)

    def test_clip_protection_after_positive_gain_stays_within_unit_bounds(self):
        sr = 100
        wave = [[0.8] * sr]
        boosted = delivery.apply_clip_mix_envelope(
            wave,
            sr,
            window_start_sec=0.0,
            clip_start_sec=0.0,
            clip_end_sec=1.0,
            gain_db=12.0,
        )
        protected, _ = delivery.mix_audio_buses(
            None,
            (boosted, sr),
            mode="replace",
            soundtrack_gain_db=6.0,
            clip_protect=True,
        )
        max_abs = max(abs(s) for ch in protected for s in ch)
        self.assertLessEqual(max_abs, 1.0)
        self.assertGreater(max_abs, 0.95)

    def test_apply_clip_mix_envelope_volume_keyframes_parity_and_fades(self):
        sr = 100  # 100 Hz -> 400 samples for 4.0 seconds
        kfs = [
            {"t_sec": 0.5, "gain_db": 0.0},
            {"t_sec": 1.5, "gain_db": -12.0},
            {"t_sec": 2.5, "gain_db": -12.0},
            {"t_sec": 3.5, "gain_db": 0.0},
        ]
        wave_py = [[1.0] * (4 * sr)]
        py_out = delivery.apply_clip_mix_envelope(
            wave_py,
            sr,
            window_start_sec=0.0,
            clip_start_sec=0.0,
            clip_end_sec=4.0,
            fade_in_sec=0.5,
            fade_out_sec=0.5,
            volume_keyframes=kfs,
        )
        g_duck = math.pow(10.0, -12.0 / 20.0)
        # t = 0.0s -> fade_in = 0.0
        self.assertAlmostEqual(py_out[0][0], 0.0, places=5)
        # t = 0.25s -> hold first kf (1.0) * fade_in (0.5)
        self.assertAlmostEqual(py_out[0][25], 0.5, places=4)
        # t = 0.5s -> 1.0 * 1.0
        self.assertAlmostEqual(py_out[0][50], 1.0, places=4)
        # t = 1.0s -> midpoint between 1.0 and g_duck
        self.assertAlmostEqual(py_out[0][100], 0.5 * (1.0 + g_duck), places=4)
        # t = 2.0s -> flat duck hold
        self.assertAlmostEqual(py_out[0][200], g_duck, places=4)
        # t = 3.0s -> midpoint ramping back up
        self.assertAlmostEqual(py_out[0][300], 0.5 * (1.0 + g_duck), places=4)
        # t = 3.75s -> hold last kf (1.0) * fade_out (0.5)
        self.assertAlmostEqual(py_out[0][375], 0.5, places=4)

        # Verify NumPy path matches pure-Python path
        try:
            import numpy as np
        except ImportError:
            np = None
        if np is not None:
            wave_np = np.ones((1, 4 * sr), dtype=np.float32)
            np_out = delivery.apply_clip_mix_envelope(
                wave_np,
                sr,
                window_start_sec=0.0,
                clip_start_sec=0.0,
                clip_end_sec=4.0,
                fade_in_sec=0.5,
                fade_out_sec=0.5,
                volume_keyframes=kfs,
            )
            for i in range(4 * sr):
                self.assertAlmostEqual(float(np_out[0, i]), py_out[0][i], places=5)

        # Verify PyTorch path matches pure-Python path
        try:
            import torch
        except ImportError:
            torch = None
        if torch is not None:
            wave_pt = torch.ones((1, 4 * sr), dtype=torch.float32)
            pt_out = delivery.apply_clip_mix_envelope(
                wave_pt,
                sr,
                window_start_sec=0.0,
                clip_start_sec=0.0,
                clip_end_sec=4.0,
                fade_in_sec=0.5,
                fade_out_sec=0.5,
                volume_keyframes=kfs,
            )
            for i in range(4 * sr):
                self.assertAlmostEqual(float(pt_out[0, i].item()), py_out[0][i], places=5)


try:
    import torch  # noqa: F401
    from h3_continuity import audio_tracks as _audio_tracks
    _HAS_TORCH = True
except ImportError:
    _HAS_TORCH = False


@unittest.skipUnless(_HAS_TORCH, "torch/ComfyUI not installed in host test env")
class AudioTracksTorchMixTests(unittest.TestCase):
    def test_place_and_soundtrack_slot_audios_apply_gain_fades_mute_and_solo(self):
        import torch
        rate = 1200
        parts = [{"frames": 96, "coverage": [{"box": "b1", "first": 0, "frames": 96}]}]
        c_music = _clip("audio4", gain_db=-12.0, fade_in_sec=1.0, fade_out_sec=1.0)
        c_voice = _clip("audio5", gain_db=0.0, solo=True)
        sources = {
            "audio4": {"waveform": torch.ones(1, 1, 4 * rate), "sample_rate": rate},
            "audio5": {"waveform": torch.full((1, 1, 4 * rate), 0.5), "sample_rate": rate},
        }
        # Solo on audio5 silences audio4
        mixed, sr = _audio_tracks.place([c_music, c_voice], sources, parts)
        self.assertEqual(sr, rate)
        self.assertAlmostEqual(float(mixed[0, 2 * rate].item()), 0.5, places=4)

        # Unsoloed: both sum with gain and fades
        c_voice["solo"] = False
        mixed2, _ = _audio_tracks.place([c_music, c_voice], sources, parts)
        expected_music = math.pow(10.0, -12.0 / 20.0)
        self.assertAlmostEqual(float(mixed2[0, 0].item()), 0.5, places=4)
        self.assertAlmostEqual(float(mixed2[0, 2 * rate].item()), 0.5 + expected_music, places=4)

    def test_range_sliced_continuous_clip_matches_full_export_fade_envelope(self):
        import torch
        rate = 1200  # 50 samples per 24fps frame
        clip = _clip("audio4", start=0.0, source_start=0.0, duration=4.0, fade_in_sec=1.5, fade_out_sec=1.5)
        sources = {"audio4": {"waveform": torch.ones(1, 1, 4 * rate), "sample_rate": rate}}
        full_parts = [{"frames": 96, "coverage": [{"box": "b1", "first": 0, "frames": 96}]}]
        full_wave, _ = _audio_tracks.place([clip], sources, full_parts, movie_offset=0)

        # Range [24, 72) = [1.0s, 3.0s]: overlaps tail of fade-in (1.0..1.5s) and head of fade-out (2.5..3.0s)
        range_parts = [{"frames": 48, "coverage": [{"box": "b1", "first": 24, "frames": 48}]}]
        range_wave, _ = _audio_tracks.place([clip], sources, range_parts, movie_offset=24)
        expected_slice = full_wave[:, 1 * rate : 3 * rate]
        self.assertTrue(torch.allclose(range_wave, expected_slice, atol=1e-5))
        # Verify partial ramp slope at range edges rather than 0.0 false fades
        self.assertAlmostEqual(float(range_wave[0, 0].item()), 1.0 / 1.5, places=4)
        self.assertAlmostEqual(float(range_wave[0, -1].item()), (1.0 + 1.0 / rate) / 1.5, places=3)

        # Middle range [36, 60) = [1.5s, 2.5s]: strictly inside flat sustain -> unity gain everywhere
        mid_parts = [{"frames": 24, "coverage": [{"box": "b1", "first": 36, "frames": 24}]}]
        mid_wave, _ = _audio_tracks.place([clip], sources, mid_parts, movie_offset=36)
        self.assertTrue(torch.allclose(mid_wave, torch.ones_like(mid_wave), atol=1e-5))

    def test_range_sliced_box_bound_and_bridge_interrupted_fades_match_full_export(self):
        import torch
        from h3_continuity import audio_windows
        rate = 1200  # 50 samples per 24fps frame
        clip = _clip("audio4", start=0.0, source_start=0.0, duration=8.0, fade_in_sec=2.0, fade_out_sec=2.0)
        box_spans = [{"id": "a", "start": 0.0, "duration": 4.0}, {"id": "b", "start": 4.0, "duration": 4.0}]
        clip["box_windows"] = audio_windows.capture(clip, box_spans, {"file": clip["file"]})
        clip["windows"] = audio_windows.resolve(clip, box_spans)
        sources = {"audio4": {"waveform": torch.ones(1, 1, 10 * rate), "sample_rate": rate}}

        # Full output: box_a (96f = 4.0s) + inserted bridge (12f = 0.5s) + box_b (96f = 4.0s) = 204f (8.5s)
        full_parts = [
            {"frames": 96, "coverage": [{"box": "a", "first": 0, "frames": 96}]},
            {"frames": 12, "coverage": []},
            {"frames": 96, "coverage": [{"box": "b", "first": 0, "frames": 96}]},
        ]
        full_wave, _ = _audio_tracks.place([clip], sources, full_parts, movie_offset=0)

        # Range [24, 180) = [1.0s, 7.5s] spanning across the bridge and overlapping both fades
        across_parts = [
            {"frames": 72, "coverage": [{"box": "a", "first": 24, "frames": 72}]},
            {"frames": 12, "coverage": []},
            {"frames": 72, "coverage": [{"box": "b", "first": 0, "frames": 72}]},
        ]
        across_wave, _ = _audio_tracks.place([clip], sources, across_parts, movie_offset=24)
        self.assertTrue(torch.allclose(across_wave, full_wave[:, 1 * rate : int(7.5 * rate)], atol=1e-5))

        # Range [132, 204) = [5.5s, 8.5s] strictly after the bridge (movie_offset = 96 + 24 = 120)
        after_parts = [{"frames": 72, "coverage": [{"box": "b", "first": 24, "frames": 72}]}]
        after_spans = _audio_tracks.clip_spans_on_output([clip], full_parts, output_offset_sec=132 / 24.0)
        after_wave, _ = _audio_tracks.place([clip], sources, after_parts, movie_offset=120, clip_spans=after_spans)
        self.assertTrue(torch.allclose(after_wave, full_wave[:, int(5.5 * rate) : int(8.5 * rate)], atol=1e-5))

        # Cross-bridge fades (fade_in_sec=6.0, fade_out_sec=6.0) with a range strictly BEFORE the bridge [0, 72) = [0s, 3.0s]
        # Full output span is 8.5s (4.0s + 0.5s bridge + 4.0s), so fades clamp to 4.25s each (NOT 4.0s).
        for is_box_bound in (False, True):
            cross_clip = _clip("audio4", start=0.0, source_start=0.0, duration=8.0, fade_in_sec=6.0, fade_out_sec=6.0)
            if is_box_bound:
                cross_clip["box_windows"] = audio_windows.capture(cross_clip, box_spans, {"file": cross_clip["file"]})
                cross_clip["windows"] = audio_windows.resolve(cross_clip, box_spans)
            full_spans = _audio_tracks.clip_spans_on_output([cross_clip], full_parts, output_offset_sec=0.0)
            self.assertAlmostEqual(full_spans["audio4"][0], 0.0, places=6)
            self.assertAlmostEqual(full_spans["audio4"][1], 8.5, places=6)
            cross_full, _ = _audio_tracks.place([cross_clip], sources, full_parts, movie_offset=0, clip_spans=full_spans)

            before_parts = [{"frames": 72, "coverage": [{"box": "a", "first": 0, "frames": 72}]}]
            before_spans = _audio_tracks.clip_spans_on_output([cross_clip], full_parts, output_offset_sec=0.0)
            before_wave, _ = _audio_tracks.place([cross_clip], sources, before_parts, movie_offset=0, clip_spans=before_spans)
            self.assertTrue(
                torch.allclose(before_wave, cross_full[:, : 3 * rate], atol=1e-5),
                f"range strictly before bridge drifted (box_bound={is_box_bound})",
            )

            after_cross_spans = _audio_tracks.clip_spans_on_output([cross_clip], full_parts, output_offset_sec=132 / 24.0)
            after_cross_wave, _ = _audio_tracks.place(
                [cross_clip], sources, after_parts, movie_offset=120, clip_spans=after_cross_spans
            )
            self.assertTrue(
                torch.allclose(after_cross_wave, cross_full[:, int(5.5 * rate) : int(8.5 * rate)], atol=1e-5),
                f"range strictly after bridge drifted (box_bound={is_box_bound})",
            )

        # Single-track left-trimmed box_windows (trim_in=24f = 1.0s): full-output span starts at 0.0s, not -1.0s
        trimmed_clip = _clip("audio4", start=0.0, source_start=0.0, duration=3.0, fade_in_sec=1.0, fade_out_sec=0.0)
        trimmed_box_spans = [{"id": "a", "start": 0.0, "duration": 3.0}]
        trimmed_clip["box_windows"] = audio_windows.capture(trimmed_clip, trimmed_box_spans, {"file": trimmed_clip["file"]})
        trimmed_clip["windows"] = audio_windows.resolve(trimmed_clip, trimmed_box_spans)
        trimmed_full_parts = [{"frames": 48, "coverage": [{"box": "a", "first": 24, "frames": 48}]}]
        trimmed_spans = _audio_tracks.clip_spans_on_output([trimmed_clip], trimmed_full_parts, output_offset_sec=0.0)
        self.assertAlmostEqual(trimmed_spans["audio4"][0], 0.0, places=6)
        self.assertAlmostEqual(trimmed_spans["audio4"][1], 2.0, places=6)
        trimmed_wave, _ = _audio_tracks.place([trimmed_clip], sources, trimmed_full_parts, clip_spans=trimmed_spans)
        # Fade-in begins at t=0.0s (sample 0 == 0.0), not already at unity
        self.assertAlmostEqual(float(trimmed_wave[0, 0].item()), 0.0, places=4)
        self.assertAlmostEqual(float(trimmed_wave[0, rate // 2].item()), 0.5, places=3)

    def test_write_previews_clip_protects_hot_soundtrack(self):
        import ast
        import os
        from pathlib import Path
        import types
        import torch
        from h3_continuity import timing

        rate = 1200
        parts = [
            {"frames": 24, "coverage": [{"box": "b1", "first": 0, "frames": 24}]},
            {"frames": 24, "coverage": [{"box": "b2", "first": 0, "frames": 24}]},
            {"frames": 24, "coverage": [{"box": "b3", "first": 0, "frames": 24}]},
        ]
        c1 = _clip("audio4", duration=3.0, gain_db=6.0)
        c2 = _clip("audio5", duration=3.0, gain_db=6.0)
        sources = {
            "audio4": {"waveform": torch.full((1, 1, 3 * rate), 0.9), "sample_rate": rate},
            "audio5": {"waveform": torch.full((1, 1, 3 * rate), 0.9), "sample_rate": rate},
        }
        hot_wave, hot_rate = _audio_tracks.place([c1, c2], sources, parts)
        self.assertGreater(float(hot_wave.abs().max().item()), 3.0)

        # Extract write_previews from h3_continuity/nodes.py and verify it protects soundtrack audio before encoding
        repo_root = Path(__file__).resolve().parents[2]
        src = (repo_root / "h3_continuity" / "nodes.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        wp_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "write_previews")
        captured_audio = []
        before_entry = {"stem": "b1", "video": {"file": "b1.mp4", "fps": 24.0}, "frames": 24}
        cand_entry = {"stem": "cand", "video": {"file": "cand.mp4", "fps": 24.0}, "timeline": {"left": 4, "right": 4}}
        after_entry = {"stem": "b3", "video": {"file": "b3.mp4", "fps": 24.0}, "frames": 24}
        ns = {
            "os": os,
            "PREVIEW_FRAMES": 12,
            "timing": timing,
            "store": types.SimpleNamespace(played_frames=lambda e: 24),
            "ordered_parts": lambda manifest, spliced, cands: [
                (before_entry, 0, 24, False),
                (cand_entry, 0, 24, False),
                (after_entry, 0, 24, False),
            ],
            "audio_parts": lambda manifest, ordered: parts,
            "audio_tracks": _audio_tracks,
            "_soundtrack_audio": lambda folder, st, p, ordered, **kw: (hot_wave.clone(), hot_rate),
            "_video_windows": lambda folder, windows: windows,
            "_generated_audio": lambda folder, windows: None,
            "media": types.SimpleNamespace(
                mix_audio_buses=delivery.mix_audio_buses,
                build_full_video=lambda path, vw, audio, crf: (captured_audio.append(audio), (path, ""))[1],
            ),
        }
        exec(compile(ast.Module(body=[wp_node], type_ignores=[]), "nodes.py", "exec"), ns)
        err = ns["write_previews"]("/tmp", {"segments": []}, cand_entry, 16, soundtrack=[c1, c2])
        self.assertEqual(err, "")
        self.assertEqual(len(captured_audio), 2)
        for wave_out, sr_out in captured_audio:
            self.assertEqual(sr_out, rate)
            max_abs = float(wave_out.abs().max().item())
            self.assertLessEqual(max_abs, 1.0)
            self.assertGreater(max_abs, 0.95)

    def test_place_preserves_headroom_loop_wrap_tail_fades_and_mastering_paths(self):
        import torch
        from unittest import mock
        rate = 2400
        parts = [{"frames": 48, "coverage": [{"box": "b1", "first": 0, "frames": 48}]}]
        c1 = _clip("audio4", duration=2.5, gain_db=0.0)
        c2 = _clip("audio5", duration=2.5, gain_db=0.0)
        sources = {
            "audio4": {"waveform": torch.full((1, 1, 3 * rate), 0.9), "sample_rate": rate},
            "audio5": {"waveform": torch.full((1, 1, 3 * rate), 0.9), "sample_rate": rate},
        }
        # Overlapping clips sum to 1.8 without premature tanh limiting
        hot_bus, sr = _audio_tracks.place([c1, c2], sources, parts, loop_wrap=False)
        self.assertEqual(sr, rate)
        self.assertAlmostEqual(float(hot_bus.abs().max().item()), 1.8, places=4)

        # loop_wrap=True also preserves floating-point peaks > 1.0 without hard .clamp_(-1, 1)
        hot_loop, _ = _audio_tracks.place([c1, c2], sources, parts, loop_wrap=True)
        self.assertGreater(float(hot_loop.abs().max().item()), 1.7)

        # loop_wrap=True with fade_out extending past trimmed final frame evaluates unsliced span smoothly
        faded = _clip("audio4", start=0.0, source_start=0.0, duration=49 / 24.0, fade_out_sec=1.0)
        faded_sources = {"audio4": {"waveform": torch.ones(1, 1, 3 * rate), "sample_rate": rate}}
        faded_plain, _ = _audio_tracks.place([faded], faded_sources, parts, loop_wrap=False)
        faded_loop, _ = _audio_tracks.place([faded], faded_sources, parts, loop_wrap=True)
        # Main pass end at 48/24 has 1/24s remaining of 1.0s fade-out -> ~1/24 (~0.0417), NOT 0.0
        self.assertAlmostEqual(float(faded_plain[0, -1].item()), (1.0 / 24.0 + 1.0 / rate) / 1.0, places=2)
        self.assertEqual(faded_loop.shape, faded_plain.shape)

        # mix_audio_buses with clip_protect=False retains 1.8 peak; clip_protect=True limits <= 1.0 in zero-gain replace
        unprot, _ = delivery.mix_audio_buses(None, (hot_bus, rate), mode="replace", soundtrack_gain_db=0.0, clip_protect=False)
        prot, _ = delivery.mix_audio_buses(None, (hot_bus, rate), mode="replace", soundtrack_gain_db=0.0, clip_protect=True)
        self.assertAlmostEqual(float(unprot.abs().max().item()), 1.8, places=4)
        self.assertLessEqual(float(prot.abs().max().item()), 1.0)
        self.assertGreater(float(prot.abs().max().item()), 0.98)

        # soundtrack_slot_audios honors clip_protect=True vs clip_protect=False
        hot_clip = _clip("audio4", duration=2.0, gain_db=6.0)
        with mock.patch.object(_audio_tracks, "read", return_value={"waveform": torch.full((1, 1, 3 * rate), 0.9), "sample_rate": rate}):
            stems_prot = _audio_tracks.soundtrack_slot_audios([hot_clip], parts, clip_protect=True)
            stems_raw = _audio_tracks.soundtrack_slot_audios([hot_clip], parts, clip_protect=False)
        self.assertLessEqual(float(stems_prot["audio4"][0].abs().max().item()), 1.0)
        self.assertGreater(float(stems_raw["audio4"][0].abs().max().item()), 1.5)

    def test_place_volume_keyframes_range_slice_matches_full_export(self):
        import torch
        rate = 1200
        kfs = [
            {"t_sec": 0.5, "gain_db": 0.0},
            {"t_sec": 1.5, "gain_db": -12.0},
            {"t_sec": 2.5, "gain_db": -12.0},
            {"t_sec": 3.5, "gain_db": 0.0},
        ]
        clip = _clip("audio4", start=0.0, source_start=0.0, duration=4.0, fade_in_sec=0.25, fade_out_sec=0.25, volume_keyframes=kfs)
        sources = {"audio4": {"waveform": torch.ones(1, 1, 4 * rate), "sample_rate": rate}}
        full_parts = [{"frames": 96, "coverage": [{"box": "b1", "first": 0, "frames": 96}]}]
        full_wave, _ = _audio_tracks.place([clip], sources, full_parts, movie_offset=0)

        # Range [24, 72) = [1.0s, 3.0s] spans mid-duck ramp down, flat duck, and ramp up
        range_parts = [{"frames": 48, "coverage": [{"box": "b1", "first": 24, "frames": 48}]}]
        range_wave, _ = _audio_tracks.place([clip], sources, range_parts, movie_offset=24)
        self.assertTrue(torch.allclose(range_wave, full_wave[:, 1 * rate : 3 * rate], atol=1e-5))

    def test_volume_keyframes_duplicate_t_sec_parity_across_backends(self):
        import numpy as np
        import torch

        rate = 100
        # Duplicate t_sec at start (t=0.0), middle (t=1.0), and end (t=2.0)
        kfs = [
            {"t_sec": 0.0, "gain_db": -12.0},
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 1.0, "gain_db": 0.0},
            {"t_sec": 1.0, "gain_db": -12.0},
            {"t_sec": 2.0, "gain_db": -12.0},
            {"t_sec": 2.0, "gain_db": 0.0},
        ]
        n = 2 * rate + 1
        kw = dict(window_start_sec=0.0, clip_start_sec=0.0, clip_end_sec=2.0, volume_keyframes=kfs)
        out_py = delivery.apply_clip_mix_envelope([[1.0] * n], rate, **kw)[0]
        out_np = delivery.apply_clip_mix_envelope(np.ones((1, n), dtype=np.float32), rate, **kw)[0].tolist()
        out_pt = delivery.apply_clip_mix_envelope(torch.ones((1, n), dtype=torch.float32), rate, **kw)[0].tolist()

        g_duck = 10.0 ** (-12.0 / 20.0)
        for i in range(n):
            self.assertAlmostEqual(out_py[i], out_np[i], places=5, msg=f"py vs np diverged at sample {i}")
            self.assertAlmostEqual(out_py[i], out_pt[i], places=5, msg=f"py vs pt diverged at sample {i}")
        # Right-limit at t=0.0 is 0 dB (1.0), before t=1.0 is 1.0, at t=1.0 steps to -12 dB, at t=2.0 steps to 1.0
        self.assertAlmostEqual(out_py[0], 1.0, places=5)
        self.assertAlmostEqual(out_py[rate - 1], 1.0, places=5)
        self.assertAlmostEqual(out_py[rate], g_duck, places=5)
        self.assertAlmostEqual(out_py[2 * rate - 1], g_duck, places=5)
        self.assertAlmostEqual(out_py[2 * rate], 1.0, places=5)

    def test_volume_keyframes_max_cap_enforced_in_schema(self):
        max_kfs = timeline.AUDIO_VOLUME_KEYFRAMES_MAX
        ok_kfs = [{"t_sec": round(i * 4.0 / max_kfs, 4), "gain_db": 0.0} for i in range(max_kfs)]
        ok_doc = {
            "requires": [timeline.AUDIO_MIX_FEATURE],
            "boxes": [{"id": "b1", "frames": 96, "exact": True}],
            "audio_clips": [
                {
                    "slot": "audio4",
                    "file": {"type": "input", "filename": "music.wav"},
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "volume_keyframes": ok_kfs,
                }
            ],
        }
        parsed = timeline.parse(json.dumps(ok_doc))
        self.assertEqual(len(parsed.audio_clips[0]["volume_keyframes"]), max_kfs)

        too_many_kfs = [{"t_sec": round(i * 4.0 / (max_kfs + 1), 4), "gain_db": 0.0} for i in range(max_kfs + 1)]
        bad_doc = {
            **ok_doc,
            "audio_clips": [{**ok_doc["audio_clips"][0], "volume_keyframes": too_many_kfs}],
        }
        with self.assertRaisesRegex(ValueError, f"at most {max_kfs}"):
            timeline.parse(json.dumps(bad_doc))

    def test_mix_fields_guards_invalid_volume_keyframes_and_omits_empty(self):
        from h3_continuity import audio_tracks

        # All-invalid entries -> volume_keyframes key omitted completely
        all_bad = {
            "volume_keyframes": [
                "not-a-dict",
                {"t_sec": True, "gain_db": 0.0},
                {"t_sec": 1.0, "gain_db": False},
                {"t_sec": "1.0", "gain_db": -6.0},
                {"t_sec": float("nan"), "gain_db": 0.0},
                {"t_sec": 1.0, "gain_db": float("inf")},
                {"t_sec": 1.0},
            ]
        }
        self.assertNotIn("volume_keyframes", audio_tracks._mix_fields(all_bad))

        # Mixed valid and invalid -> keeps only valid finite numeric entries
        mixed = {
            "volume_keyframes": [
                {"t_sec": True, "gain_db": -6.0},
                {"t_sec": 1.5, "gain_db": -12},
                {"t_sec": float("-inf"), "gain_db": 0.0},
                {"t_sec": 3, "gain_db": 0.0},
            ]
        }
        self.assertEqual(
            audio_tracks._mix_fields(mixed)["volume_keyframes"],
            [{"t_sec": 1.5, "gain_db": -12.0}, {"t_sec": 3.0, "gain_db": 0.0}],
        )


if __name__ == "__main__":
    unittest.main()
