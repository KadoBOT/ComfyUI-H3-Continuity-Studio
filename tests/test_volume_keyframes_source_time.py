"""Unit tests for clip-elapsed source-time volume_keyframes across delivery, audio_tracks, and nle_interchange."""

from __future__ import annotations

import importlib
import math
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _load_delivery():
    return importlib.import_module("h3_continuity.delivery")


def _load_nle_interchange():
    return importlib.import_module("h3_continuity.nle_interchange")


class DeliverySourceTimeEnvelopeTest(unittest.TestCase):
    def test_apply_clip_mix_envelope_source_offset_and_reverse_python_list(self):
        delivery = _load_delivery()
        sr = 100
        # 4.0s constant-1.0 mono waveform spanning output [4.0, 8.0)
        wave = [[1.0] * (4 * sr)]
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 3.5, "gain_db": 0.0},
            {"t_sec": 4.0, "gain_db": -24.0},
        ]
        # Window [4.0, 8.0) plays source [2.0, 6.0) of a 6.0s clip whose stretched span is [0.0, 8.0)
        # source_offset_sec = win_src_elapsed - (win_start - span_start) = 2.0 - 4.0 = -2.0
        out = delivery.apply_clip_mix_envelope(
            wave,
            sr,
            window_start_sec=4.0,
            clip_start_sec=0.0,
            clip_end_sec=8.0,
            volume_keyframes=kfs,
            source_offset_sec=-2.0,
            keyframe_duration_sec=6.0,
        )
        duck = 10.0 ** (-24.0 / 20.0)
        # output_t = 4.0 (idx 0) -> local_t = 2.0 -> 0 dB
        self.assertAlmostEqual(out[0][0], 1.0, places=5)
        # output_t = 5.5 (idx 150) -> local_t = 3.5 -> 0 dB
        self.assertAlmostEqual(out[0][150], 1.0, places=5)
        # output_t = 6.0 (idx 200) -> local_t = 4.0 -> -24 dB
        self.assertAlmostEqual(out[0][200], duck, places=5)

    def test_apply_clip_mix_envelope_reverse_keeps_edge_fades_intact(self):
        delivery = _load_delivery()
        sr = 100
        wave = [[1.0] * (4 * sr)]
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 1.0, "gain_db": -24.0},
            {"t_sec": 4.0, "gain_db": 0.0},
        ]
        out = delivery.apply_clip_mix_envelope(
            wave,
            sr,
            window_start_sec=0.0,
            clip_start_sec=0.0,
            clip_end_sec=4.0,
            fade_in_sec=0.5,
            volume_keyframes=kfs,
            source_offset_sec=0.0,
            reverse=True,
            keyframe_duration_sec=4.0,
        )
        duck = 10.0 ** (-24.0 / 20.0)
        # Fade-in still ramps from 0 at output_t = 0.0; at t=0.25s (local_t=3.75s) fade=0.5 * interpolated kf gain
        self.assertAlmostEqual(out[0][0], 0.0, places=5)
        expected_at_025 = 0.5 * (duck + (1.0 - duck) * ((3.75 - 1.0) / (4.0 - 1.0)))
        self.assertAlmostEqual(out[0][25], expected_at_025, places=4)
        # Reversed keyframe at t_sec=1.0 fires at output_t = 3.0 (idx 300)
        self.assertAlmostEqual(out[0][300], duck, places=5)


class NleInterchangeSourceTimeKeyframesTest(unittest.TestCase):
    def test_piece_volume_keyframes_across_inserted_bridge(self):
        nle = _load_nle_interchange()
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 3.5, "gain_db": 0.0},
            {"t_sec": 4.0, "gain_db": -24.0},
        ]
        # Post-bridge segment: output [4.0, 8.0], clip span [0.0, 8.0], source_offset_sec = 2.0
        # Segment starts at source frame 48 (2.0s) and has duration 96 frames (4.0s) at 24 fps
        out_kfs = nle._piece_volume_keyframes(
            seg_start_sec=4.0,
            seg_end_sec=8.0,
            span_start_sec=0.0,
            span_end_sec=8.0,
            gain_db=0.0,
            fin_sec=0.0,
            fout_sec=0.0,
            volume_keyframes=kfs,
            clip_src_start_f=48,
            clip_dur_f=96,
            fps=24.0,
            source_offset_sec=2.0,
            reverse=False,
        )
        by_frame = dict(out_kfs)
        # Frame 48 (output_t=4.0, source 2.0s) -> 0dB
        self.assertEqual(by_frame[48], "0dB")
        # Frame 84 (output_t=5.5, source 3.5s) -> 0dB
        self.assertEqual(by_frame[84], "0dB")
        # Frame 96 (output_t=6.0, source 4.0s) -> -24dB
        self.assertEqual(by_frame[96], "-24dB")
        # Frame 144 (output_t=8.0, source 6.0s) -> -24dB
        self.assertEqual(by_frame[144], "-24dB")

    def test_piece_volume_keyframes_reversed_segment(self):
        nle = _load_nle_interchange()
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 1.0, "gain_db": -24.0},
            {"t_sec": 4.0, "gain_db": 0.0},
        ]
        # Reversed segment over [0.0, 4.0]: source t_sec=1.0 maps to output_t=3.0 (frame 72)
        out_kfs = nle._piece_volume_keyframes(
            seg_start_sec=0.0,
            seg_end_sec=4.0,
            span_start_sec=0.0,
            span_end_sec=4.0,
            gain_db=0.0,
            fin_sec=0.0,
            fout_sec=0.0,
            volume_keyframes=kfs,
            clip_src_start_f=0,
            clip_dur_f=96,
            fps=24.0,
            source_offset_sec=0.0,
            reverse=True,
        )
        by_frame = dict(out_kfs)
        self.assertEqual(by_frame[0], "0dB")
        self.assertEqual(by_frame[72], "-24dB")
        self.assertEqual(by_frame[96], "0dB")

    def test_collect_interchange_model_sets_source_offset_and_reverse(self):
        nle = _load_nle_interchange()
        # 2 boxes (48f + 96f) with a 48f inserted bridge before b2
        projector = nle._BridgeProjector(
            [{"at": 48, "frames": 48, "id": "br1"}],
            raw_end=144,
        )
        sc = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 6.0,
            "in_full_video": True,
        }
        segs = nle._project_soundtrack_segments(sc, projector, None)
        self.assertEqual(segs, [(0, 0, 48, False), (96, 48, 96, False)])

        # Box-locked reversed window preserves reverse=True
        rev_parts = [
            {"frames": 96, "coverage": [{"box": "b1", "first": 0, "frames": 96, "reverse": True, "visible_frames": 96}]},
        ]
        rev_sc = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.0,
            "box_locked": True,
            "windows": [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}],
        }
        rev_segs = nle._project_soundtrack_segments(rev_sc, projector, rev_parts)
        self.assertEqual(rev_segs, [(0, 0, 96, True)])


class AudioTracksPlaceSourceTimeTest(unittest.TestCase):
    def _import_audio_tracks_with_stubs(self):
        try:
            import torch
        except ImportError:
            self.skipTest("torch is required to test audio_tracks.place")

        # Install minimal ComfyUI stubs only if absent, cleaning up afterwards
        added_modules = []
        added_pkg_attrs = []
        if "folder_paths" not in sys.modules:
            fp = types.ModuleType("folder_paths")
            sys.modules["folder_paths"] = fp
            added_modules.append("folder_paths")
        if "comfy_extras" not in sys.modules:
            ce = types.ModuleType("comfy_extras")
            ce.__path__ = []
            sys.modules["comfy_extras"] = ce
            added_modules.append("comfy_extras")
        if "comfy_extras.nodes_audio" not in sys.modules:
            na = types.ModuleType("comfy_extras.nodes_audio")
            na.load = lambda *a, **k: None
            sys.modules["comfy_extras.nodes_audio"] = na
            added_modules.append("comfy_extras.nodes_audio")
        if "comfy_api" not in sys.modules:
            ca = types.ModuleType("comfy_api")
            ca.__path__ = []
            sys.modules["comfy_api"] = ca
            added_modules.append("comfy_api")
        if "comfy_api.latest" not in sys.modules:
            cal = types.ModuleType("comfy_api.latest")
            cal.io = types.SimpleNamespace(FolderType=types.SimpleNamespace(output="output"))
            cal.ui = types.SimpleNamespace(AudioSaveHelper=types.SimpleNamespace(save_audio=lambda *a, **k: [{}]))
            sys.modules["comfy_api.latest"] = cal
            added_modules.append("comfy_api.latest")
        if "h3_continuity.timeline" not in sys.modules:
            # Avoid pulling full timeline.py (which imports yaml/aiohttp/comfy_execution)
            tl = types.ModuleType("h3_continuity.timeline")
            sys.modules["h3_continuity.timeline"] = tl
            added_modules.append("h3_continuity.timeline")
            import h3_continuity
            if not hasattr(h3_continuity, "timeline"):
                added_pkg_attrs.append("timeline")

        def _cleanup():
            for mod_name in ("h3_continuity.audio_tracks", *added_modules):
                sys.modules.pop(mod_name, None)
            import h3_continuity
            for attr in ("audio_tracks", *added_pkg_attrs):
                if hasattr(h3_continuity, attr):
                    delattr(h3_continuity, attr)

        self.addCleanup(_cleanup)
        sys.modules.pop("h3_continuity.audio_tracks", None)
        return importlib.import_module("h3_continuity.audio_tracks"), torch

    def test_place_evaluates_volume_keyframes_in_source_time_across_bridge_and_through_bridges(self):
        audio_tracks, torch = self._import_audio_tracks_with_stubs()
        sr = 240  # 10 samples per 24fps frame
        # 6.0s constant 1.0 waveform
        src_wave = torch.ones((1, 1, 6 * sr), dtype=torch.float32)
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 3.5, "gain_db": 0.0},
            {"t_sec": 4.0, "gain_db": -24.0},
        ]
        # Parts: 48f (2.0s) video, 48f (2.0s) inserted bridge, 96f (4.0s) video => 192f (8.0s)
        parts = [
            {"frames": 48, "coverage": [{"box": "b1", "first": 0, "frames": 48}]},
            {"frames": 48, "coverage": []},
            {"frames": 96, "coverage": [{"box": "b2", "first": 0, "frames": 96}]},
        ]
        clip = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 6.0,
            "volume_keyframes": kfs,
        }
        out, out_sr = audio_tracks.place([clip], {"audio4": {"waveform": src_wave, "sample_rate": sr}}, parts)
        self.assertEqual(out_sr, sr)
        duck = 10.0 ** (-24.0 / 20.0)
        # During bridge [2.0, 4.0): silent
        self.assertAlmostEqual(float(out[0, int(3.0 * sr)].item()), 0.0, places=5)
        # At output_t = 4.0 (source 2.0s): 0 dB
        self.assertAlmostEqual(float(out[0, int(4.0 * sr)].item()), 1.0, places=5)
        # At output_t = 5.5 (source 3.5s): 0 dB
        self.assertAlmostEqual(float(out[0, int(5.5 * sr)].item()), 1.0, places=5)
        # At output_t = 6.0 (source 4.0s): -24 dB
        self.assertAlmostEqual(float(out[0, int(6.0 * sr)].item()), duck, places=4)

        # through_bridges=True advances source time continuously through the bridge:
        # source 4.0s now plays at output_t = 4.0s
        tb_clip = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 6.0,
            "through_bridges": True,
            "windows": [
                {"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 2.0},
                {"box": "b2", "offset": 0.0, "start": 2.0, "source_start": 4.0, "duration": 2.0},
            ],
            "volume_keyframes": kfs,
        }
        tb_out, _ = audio_tracks.place([tb_clip], {"audio4": {"waveform": src_wave, "sample_rate": sr}}, parts)
        # At output_t = 3.0 (during bridge, source 3.0s): 0 dB
        self.assertAlmostEqual(float(tb_out[0, int(3.0 * sr)].item()), 1.0, places=5)
        # At output_t = 4.0 (source 4.0s): -24 dB
        self.assertAlmostEqual(float(tb_out[0, int(4.0 * sr)].item()), duck, places=4)

    def test_place_evaluates_volume_keyframes_in_reverse_for_reversed_box_window(self):
        audio_tracks, torch = self._import_audio_tracks_with_stubs()
        sr = 240
        # Ramp waveform from 0.2 to 1.0 so we verify both reversed samples and reversed keyframes
        n = 4 * sr
        src_wave = torch.linspace(0.2, 1.0, n, dtype=torch.float32).reshape(1, 1, n)
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 1.0, "gain_db": -24.0},
            {"t_sec": 4.0, "gain_db": 0.0},
        ]
        parts = [
            {"frames": 96, "coverage": [{"box": "b1", "first": 0, "frames": 96, "reverse": True, "visible_frames": 96}]},
        ]
        clip = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.0,
            "box_locked": True,
            "windows": [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}],
            "volume_keyframes": kfs,
        }
        out, _ = audio_tracks.place([clip], {"audio4": {"waveform": src_wave, "sample_rate": sr}}, parts)
        duck = 10.0 ** (-24.0 / 20.0)
        # At output_t = 3.0s (idx 720), flipped sample is src_wave[0, 0, n - 1 - 720] (~source 1.0s),
        # and reversed keyframe at t_sec=1.0 applies -24 dB gain!
        idx = int(3.0 * sr)
        expected_sample = float(src_wave[0, 0, n - 1 - idx].item())
        self.assertAlmostEqual(float(out[0, idx].item()), expected_sample * duck, places=4)
        # At output_t = 0.0s (source 4.0s): 0 dB gain on last sample (1.0)
        self.assertAlmostEqual(float(out[0, 0].item()), 1.0, places=4)


if __name__ == "__main__":
    unittest.main()
