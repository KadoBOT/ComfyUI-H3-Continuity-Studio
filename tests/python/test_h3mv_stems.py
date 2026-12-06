import json
import math
import os
import sys
import tempfile
import unittest

import torch

from h3_continuity import audio_tracks, timeline as rules
from .helpers import box, parse


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACK_DIR = os.path.join(ROOT, "packages", "ComfyUI-H3-MusicVideo")
if PACK_DIR not in sys.path:
    sys.path.insert(0, PACK_DIR)

from h3_music_video import nodes as h3mv_nodes, stems as h3mv_stems


class H3MVStemsTest(unittest.TestCase):
    def _make_click_and_vocal_song(self, rate: int = 16000, duration: float = 6.0):
        n = int(round(rate * duration))
        t = torch.arange(n, dtype=torch.float32) / rate
        # 120 BPM clicks (every 0.5 s) in bass/kick + high transient
        clicks = torch.zeros(n)
        for beat in range(int(duration * 2)):
            idx = int(beat * 0.5 * rate)
            clicks[idx : min(n, idx + 200)] = 0.8 * torch.sin(2 * math.pi * 80.0 * t[: min(200, n - idx)])
        # Mid-band vocal sine only during [1.0, 3.0]s
        vocals = torch.where((t >= 1.0) & (t < 3.0), 0.5 * torch.sin(2 * math.pi * 880.0 * t), torch.zeros_like(t))
        stereo = torch.stack([clicks + vocals, clicks + vocals], dim=0).unsqueeze(0).clamp(-1.0, 1.0)
        return {"waveform": stereo, "sample_rate": rate}

    def test_spectral_separation_bpm_and_disk_cache(self):
        song = self._make_click_and_vocal_song(rate=16000, duration=6.0)
        with tempfile.TemporaryDirectory() as tmp:
            first = h3mv_stems.separate_stems(song, backend="spectral", cache_dir=tmp)
            self.assertFalse(first["cached"])
            self.assertEqual(first["backend"], "spectral")
            for key in ("vocals", "drums", "bass", "other"):
                self.assertEqual(first[key]["sample_rate"], 16000)
                self.assertEqual(tuple(first[key]["waveform"].shape), (1, 2, 96000))
            # 120 BPM click track should estimate near 120 BPM (or octave multiple within tolerance)
            self.assertTrue(114.0 <= first["bpm"] <= 126.0, f"expected ~120 BPM, got {first['bpm']}")

            # Second run hits disk cache cleanly.
            second = h3mv_stems.separate_stems(song, backend="spectral", cache_dir=tmp)
            self.assertTrue(second["cached"])
            self.assertEqual(second["digest"], first["digest"])
            self.assertTrue(torch.equal(second["vocals"]["waveform"], first["vocals"]["waveform"]))

    def test_stereo_stem_packer_gates_silent_vocals_and_keeps_channels_separate(self):
        rate = 16000
        n = 4 * rate
        t = torch.arange(n, dtype=torch.float32) / rate
        # Vocals active ONLY in [0.0, 2.0)s; [2.0, 4.0)s is near-zero noise floor (-60 dB)
        v = torch.where(t < 2.0, 0.3 * torch.sin(2 * math.pi * 600.0 * t), torch.full_like(t, 1e-4))
        d = 0.6 * torch.sin(2 * math.pi * 120.0 * t)
        b = 0.4 * torch.sin(2 * math.pi * 60.0 * t)
        o = 0.2 * torch.sin(2 * math.pi * 2000.0 * t)
        mk = lambda x: {"waveform": x.unsqueeze(0).unsqueeze(0).repeat(1, 2, 1), "sample_rate": rate}

        out = h3mv_nodes.H3MV_StereoStemPacker.execute(mk(v), mk(d), mk(b), mk(o), vocal_gate_db=-38.0, vocal_agc=True)
        packed, info = out.args[0], json.loads(out.args[1])

        self.assertEqual(packed["sample_rate"], rate)
        self.assertEqual(tuple(packed["waveform"].shape), (1, 2, n))
        ch_l = packed["waveform"][0, 0]
        ch_r = packed["waveform"][0, 1]
        # Silent second half of CH-L is strictly gated to 0.0 so artist lips stay shut
        self.assertEqual(float(ch_l[2 * rate + 400 :].abs().max().item()), 0.0)
        self.assertGreater(float(ch_l[: 2 * rate].abs().max().item()), 0.5)
        # CH-R carries rhythm across the whole 4 seconds
        self.assertGreater(float(ch_r[2 * rate :].abs().max().item()), 0.5)
        self.assertAlmostEqual(info["vocal_active_ratio"], 0.5, delta=0.05)

    def test_end_to_end_stem_pinning_with_master_audio_mux_has_zero_stem_bleed(self):
        rate = 16000
        duration = 6.0
        n = int(rate * duration)
        # Distinct master WAV (+0.42 constant) vs distinct stereo stem (CH-L=-0.25, CH-R=+0.75)
        master_wave = {"waveform": torch.full((1, 2, n), 0.42), "sample_rate": rate}
        stem_wave = {
            "waveform": torch.stack([torch.full((n,), -0.25), torch.full((n,), 0.75)], dim=0).unsqueeze(0),
            "sample_rate": rate,
        }
        parsed = parse(
            [box("b001", 73, cut=True), box("b002", 68, cut=False)],
            audio_clips=[{"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": duration, "in_full_video": False}],
        )
        # H3 box slicing sees ONLY the stem on audio1
        box0 = audio_tracks.for_box(parsed, 0, 0, {"audio1": stem_wave})
        self.assertEqual(list(box0.keys()), ["audio1"])
        self.assertTrue(torch.allclose(box0["audio1"]["waveform"][0, 0], torch.tensor(-0.25)))
        self.assertTrue(torch.allclose(box0["audio1"]["waveform"][0, 1], torch.tensor(0.75)))

        # Full-video soundtrack uses master_audio snapshot with exact duration & zero stem bleed
        records = {"master_audio": {"file": {"type": "output", "subfolder": "h3_sequences/mv", "filename": "m.flac"}, "duration": duration}}
        marked = audio_tracks.marked(parsed, records)
        self.assertEqual([c["slot"] for c in marked], ["master_audio"])
        parts = [
            {"frames": 73, "coverage": [{"box": "b001", "first": 0, "frames": 73}]},
            {"frames": 68, "coverage": [{"box": "b002", "first": 0, "frames": 68}]},
        ]
        muxed, out_rate = audio_tracks.place(marked, {"master_audio": master_wave}, parts)
        self.assertEqual(out_rate, rate)
        expected_samples = round((73 + 68) / 24.0 * rate)
        self.assertLessEqual(abs(muxed.shape[-1] - expected_samples), 1)
        self.assertTrue(torch.allclose(muxed, torch.full_like(muxed, 0.42)))


if __name__ == "__main__":
    unittest.main()
