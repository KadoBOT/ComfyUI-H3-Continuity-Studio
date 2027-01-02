"""Tests for on-demand procedural sample sequence synthesis and H3 timing compliance."""

from __future__ import annotations

import os
import tempfile
import time
import unittest

try:
    import av
    import numpy as np
    from PIL import Image  # noqa: F401
    _HAS_MEDIA_DEPS = True
except ImportError:
    _HAS_MEDIA_DEPS = False

from h3_continuity import timing


class SampleSequenceTimingTest(unittest.TestCase):
    def test_sample_clip_specs_follow_h3_grid_and_40hz_audio(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        from h3_continuity import sample_sequence

        self.assertEqual(len(sample_sequence.SAMPLE_CLIP_SPECS), 2)
        c1, c2 = sample_sequence.SAMPLE_CLIP_SPECS
        self.assertEqual(c1["frames"], 56)
        self.assertEqual(c2["frames"], 51)
        self.assertEqual(c1["frames"] % timing.GRID_STEP, 5)
        self.assertEqual(c2["frames"] % timing.GRID_STEP, 0)
        self.assertEqual(timing.tokens_for_frames(c1["frames"]), 17)
        self.assertFalse(c2["cut"])
        self.assertIn("Procedural", c1["source_name"])
        self.assertIn("Procedural", c2["source_name"])

        ticks1, ticks2 = sample_sequence.validate_sample_grid(c1["frames"], c2["frames"])
        self.assertEqual(ticks1, 93)
        self.assertEqual(ticks2, 85)
        self.assertEqual(ticks1 + ticks2, timing.cumulative_ticks_for_frames(c1["frames"] + c2["frames"]))

    def test_validate_sample_grid_rejects_off_grid_lengths(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        from h3_continuity import sample_sequence

        with self.assertRaises(ValueError):
            sample_sequence.validate_sample_grid(50, 51)  # clip 1 not 17k+5
        with self.assertRaises(ValueError):
            sample_sequence.validate_sample_grid(56, 50)  # clip 2 not 17k

    def test_synthesize_and_cache_under_two_seconds_with_valid_mp4_streams(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        from h3_continuity import sample_sequence

        with tempfile.TemporaryDirectory() as tmpdir:
            t0 = time.perf_counter()
            items, was_cached = sample_sequence.ensure_sample_cache(tmpdir)
            elapsed = time.perf_counter() - t0

            self.assertFalse(was_cached)
            self.assertLess(elapsed, 2.0, f"Sample sequence synthesis took {elapsed:.2f}s (budget < 2.0s)")
            self.assertEqual(len(items), 2)

            for idx, (item, expected_frames, expected_ticks) in enumerate(zip(items, (56, 51), (93, 85))):
                self.assertTrue(os.path.isfile(item["mp4_path"]))
                self.assertTrue(os.path.isfile(item["first_png_path"]))
                self.assertTrue(os.path.isfile(item["last_png_path"]))
                self.assertTrue(os.path.isfile(item["waveform_path"]))

                wav = np.load(item["waveform_path"], allow_pickle=False)
                self.assertEqual(wav.shape, (2, expected_ticks * sample_sequence.SAMPLE_AUDIO_SAMPLES_PER_TICK))
                self.assertEqual(wav.dtype, np.float32)

                with av.open(item["mp4_path"]) as container:
                    self.assertEqual(len(container.streams.video), 1)
                    self.assertEqual(len(container.streams.audio), 1)
                    vstream = container.streams.video[0]
                    astream = container.streams.audio[0]
                    self.assertEqual(vstream.width, sample_sequence.SAMPLE_WIDTH)
                    self.assertEqual(vstream.height, sample_sequence.SAMPLE_HEIGHT)
                    self.assertEqual(int(round(float(vstream.average_rate))), 24)
                    self.assertEqual(astream.channels, 2)
                    self.assertEqual(astream.rate, 48000)
                    decoded_frames = sum(1 for _ in container.decode(video=0))
                    self.assertEqual(decoded_frames, expected_frames, f"Clip {idx + 1} frame count mismatch")

            # Second call hits cache immediately
            t1 = time.perf_counter()
            items2, was_cached2 = sample_sequence.ensure_sample_cache(tmpdir)
            cache_elapsed = time.perf_counter() - t1
            self.assertTrue(was_cached2)
            self.assertEqual(len(items2), 2)
            self.assertLess(cache_elapsed, 0.25)


if __name__ == "__main__":
    unittest.main()
