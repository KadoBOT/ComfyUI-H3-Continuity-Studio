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
        for key in ("gain_db", "fade_in_sec", "fade_out_sec", "muted", "solo"):
            self.assertNotIn(key, marked_legacy[0])

    def test_non_default_mix_fields_require_audio_mix_1(self):
        for field_patch in (
            {"gain_db": -12.0},
            {"fade_in_sec": 0.5},
            {"fade_out_sec": 1.0},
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


if __name__ == "__main__":
    unittest.main()
