"""Unit tests for clip-elapsed source-time volume_keyframes across delivery, audio_tracks, and nle_interchange."""

from __future__ import annotations

import importlib
import math
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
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

    def test_apply_clip_mix_envelope_parity_across_torch_numpy_and_python_list(self):
        delivery = _load_delivery()
        try:
            import numpy as np
            import torch
        except ImportError:
            self.skipTest("numpy and torch are required for cross-backend parity test")

        sr = 100
        n = 4 * sr
        base_list = [[0.75] * n, [0.5] * n]
        kfs = [
            {"t_sec": 0.0, "gain_db": -6.0},
            {"t_sec": 1.5, "gain_db": 0.0},
            {"t_sec": 3.0, "gain_db": -24.0},
            {"t_sec": 5.0, "gain_db": -3.0},
        ]
        cases = [
            dict(
                window_start_sec=4.0,
                clip_start_sec=0.0,
                clip_end_sec=8.0,
                fade_in_sec=0.5,
                fade_out_sec=0.75,
                volume_keyframes=kfs,
                source_offset_sec=-2.0,
                reverse=False,
                keyframe_duration_sec=6.0,
            ),
            dict(
                window_start_sec=0.0,
                clip_start_sec=0.0,
                clip_end_sec=4.0,
                fade_in_sec=0.5,
                fade_out_sec=0.75,
                volume_keyframes=kfs,
                source_offset_sec=0.5,
                reverse=True,
                keyframe_duration_sec=5.0,
            ),
        ]
        for kwargs in cases:
            py_out = delivery.apply_clip_mix_envelope([list(ch) for ch in base_list], sr, **kwargs)
            np_out = delivery.apply_clip_mix_envelope(np.array(base_list, dtype=np.float32), sr, **kwargs)
            pt_out = delivery.apply_clip_mix_envelope(torch.tensor(base_list, dtype=torch.float32), sr, **kwargs)

            py_arr = np.asarray(py_out, dtype=np.float32)
            pt_arr = pt_out.detach().cpu().numpy()
            self.assertEqual(np_out.shape, py_arr.shape)
            self.assertEqual(pt_arr.shape, py_arr.shape)
            self.assertLess(float(np.max(np.abs(np_out - py_arr))), 1e-5)
            self.assertLess(float(np.max(np.abs(pt_arr - py_arr))), 1e-5)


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
        self.assertEqual(segs, [(0, 0, 48, False, 1.0, 48), (96, 48, 96, False, 1.0, 96)])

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
        self.assertEqual(rev_segs, [(0, 0, 96, True, 1.0, 96)])

    def test_collect_interchange_model_and_build_fcpxml_in_out_range_slice_forward_and_reversed(self):
        nle = _load_nle_interchange()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "b1.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
            (tmp / "song.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVE")

            # 1. Forward 6.0s (144f) clip with -24 dB duck at t_sec=4.0 sliced to [in_frame=24, out_frame=120)
            fwd_parsed = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1", frames=144, cut=True)],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                markers=[],
                timed_text=[],
                text_lanes=[],
                audio_clips=[],
            )
            fwd_manifest = {
                "segments": [
                    {
                        "timeline": {"box": "b1"},
                        "frames": 144,
                        "context_frames": 0,
                        "video": {"file": "b1.mp4", "fps": 24, "width": 1280, "height": 720},
                        "audio_sample_rate": 48000,
                    }
                ],
                "bridges": [],
            }
            fwd_sc = [{
                "slot": "audio4",
                "path": str(tmp / "song.wav"),
                "start": 0.0,
                "source_start": 0.0,
                "duration": 6.0,
                "in_full_video": True,
                "volume_keyframes": [
                    {"t_sec": 0.0, "gain_db": 0.0},
                    {"t_sec": 3.5, "gain_db": 0.0},
                    {"t_sec": 4.0, "gain_db": -24.0},
                ],
            }]
            fwd_model = nle._collect_interchange_model(
                str(tmp),
                "fwd_range",
                fwd_parsed,
                fwd_manifest,
                soundtrack_clips=fwd_sc,
                in_frame=24,
                out_frame=120,
            )
            self.assertEqual(len(fwd_model["connected_audio"]), 1)
            fwd_ac = fwd_model["connected_audio"][0]
            self.assertEqual(fwd_ac["timeline_start"], 0)
            self.assertEqual(fwd_ac["duration"], 96)
            self.assertEqual(fwd_ac["source_start"], 24)
            self.assertAlmostEqual(fwd_ac["source_offset_sec"], 1.0, places=5)

            fwd_xml, _ = nle.build_fcpxml(
                str(tmp),
                "fwd_range",
                fwd_parsed,
                fwd_manifest,
                soundtrack_clips=fwd_sc,
                in_frame=24,
                out_frame=120,
            )
            fwd_root = ET.fromstring(fwd_xml.split("<!DOCTYPE fcpxml>\n", 1)[1])
            fwd_kfs = {
                kf.attrib["time"]: kf.attrib["value"]
                for kf in fwd_root.findall(".//adjust-volume/param/keyframeAnimation/keyframe")
            }
            # t_sec=3.5 -> frame 84 (8400/2400s), t_sec=4.0 -> frame 96 (9600/2400s)
            self.assertEqual(fwd_kfs.get("2400/2400s"), "0dB")
            self.assertEqual(fwd_kfs.get("8400/2400s"), "0dB")
            self.assertEqual(fwd_kfs.get("9600/2400s"), "-24dB")

            # 2. Reversed 4.0s (96f) box-locked clip with -24 dB duck at t_sec=1.0 sliced to [in_frame=24, out_frame=84)
            # lead_trim = 24f, trail_trim = 12f -> source_start advances by trail_trim=12, source_offset_sec=0.5s
            rev_parsed = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1", frames=96, cut=True)],
                reverse=[True],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                markers=[],
                timed_text=[],
                text_lanes=[],
                audio_clips=[],
            )
            rev_manifest = {
                "segments": [
                    {
                        "timeline": {"box": "b1"},
                        "frames": 96,
                        "context_frames": 0,
                        "video": {"file": "b1.mp4", "fps": 24, "width": 1280, "height": 720},
                        "audio_sample_rate": 48000,
                    }
                ],
                "bridges": [],
            }
            rev_sc = [{
                "slot": "audio4",
                "path": str(tmp / "song.wav"),
                "start": 0.0,
                "source_start": 0.0,
                "duration": 4.0,
                "in_full_video": True,
                "box_locked": True,
                "windows": [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}],
                "volume_keyframes": [
                    {"t_sec": 0.0, "gain_db": 0.0},
                    {"t_sec": 1.0, "gain_db": -24.0},
                    {"t_sec": 4.0, "gain_db": 0.0},
                ],
            }]
            rev_model = nle._collect_interchange_model(
                str(tmp),
                "rev_range",
                rev_parsed,
                rev_manifest,
                soundtrack_clips=rev_sc,
                in_frame=24,
                out_frame=84,
            )
            self.assertEqual(len(rev_model["connected_audio"]), 1)
            rev_ac = rev_model["connected_audio"][0]
            self.assertTrue(rev_ac.get("reverse"))
            self.assertEqual(rev_ac["timeline_start"], 0)
            self.assertEqual(rev_ac["duration"], 60)
            self.assertEqual(rev_ac["source_start"], 12)
            self.assertAlmostEqual(rev_ac["source_offset_sec"], 0.5, places=5)

            rev_xml, _ = nle.build_fcpxml(
                str(tmp),
                "rev_range",
                rev_parsed,
                rev_manifest,
                soundtrack_clips=rev_sc,
                in_frame=24,
                out_frame=84,
            )
            rev_root = ET.fromstring(rev_xml.split("<!DOCTYPE fcpxml>\n", 1)[1])
            rev_kfs = {
                kf.attrib["time"]: kf.attrib["value"]
                for kf in rev_root.findall(".//adjust-volume/param/keyframeAnimation/keyframe")
            }
            # In reversed [0..4s], t_sec=1.0 fires at output_t=3.0s (frame 72);
            # inside sliced [24..84), that is 48f after start -> clip_src_start(12) + 48 = 60f (6000/2400s)
            self.assertEqual(rev_kfs.get("6000/2400s"), "-24dB")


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

    def test_place_loop_wrap_applies_source_time_keyframes_on_extra_tail(self):
        audio_tracks, torch = self._import_audio_tracks_with_stubs()
        sr = 240
        # 5.0s constant 1.0 waveform so extra tail frame past 4.0s has valid audio
        src_wave = torch.ones((1, 1, 5 * sr), dtype=torch.float32)
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 3.0, "gain_db": 0.0},
            {"t_sec": 3.5, "gain_db": -24.0},
            {"t_sec": 4.5, "gain_db": -24.0},
        ]
        # 48f (2.0s) video, 48f (2.0s) bridge, 48f (2.0s) video => 144f (6.0s) total, 4.0s clip source
        parts = [
            {"frames": 48, "coverage": [{"box": "b1", "first": 0, "frames": 48}]},
            {"frames": 48, "coverage": []},
            {"frames": 48, "coverage": [{"box": "b2", "first": 0, "frames": 48}]},
        ]
        clip = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.5,
            "volume_keyframes": kfs,
        }
        out_wrap, out_sr = audio_tracks.place(
            [clip],
            {"audio4": {"waveform": src_wave, "sample_rate": sr}},
            parts,
            loop_wrap=True,
        )
        self.assertEqual(out_sr, sr)
        duck = 10.0 ** (-24.0 / 20.0)
        # First sample is crossfaded from the extra tail (source 4.0s -> -24 dB) toward start (0 dB),
        # so sample 0 is near duck (~0.072) rather than 1.0 (which an un-enveloped tail would produce)
        sample0 = float(out_wrap[0, 0].item())
        self.assertGreaterEqual(sample0, duck - 1e-4)
        self.assertLess(sample0, 0.15)

    def test_place_44100hz_adjacent_windows_do_not_double_add_boundary_sample(self):
        audio_tracks, torch = self._import_audio_tracks_with_stubs()
        sr = 44100
        # 3.0s constant 1.0 mono waveform at 44.1 kHz
        src_wave = torch.ones((1, 1, 3 * sr), dtype=torch.float32)
        # Adjacent windows at frames 0->7, 7->23, 23->48 where at 44.1 kHz
        # round((7/24 + 16/24) * 44100) == 42263 while round((23/24) * 44100) == 42262
        parts = [
            {"frames": 7, "coverage": [{"box": "b1", "first": 0, "frames": 7}]},
            {"frames": 16, "coverage": [{"box": "b2", "first": 0, "frames": 16}]},
            {"frames": 25, "coverage": [{"box": "b3", "first": 0, "frames": 25}]},
        ]
        clip = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 2.0,
            "box_locked": True,
            "windows": [
                {"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 7 / 24.0},
                {"box": "b2", "offset": 0.0, "start": 7 / 24.0, "source_start": 7 / 24.0, "duration": 16 / 24.0},
                {"box": "b3", "offset": 0.0, "start": 23 / 24.0, "source_start": 23 / 24.0, "duration": 25 / 24.0},
            ],
            "volume_keyframes": [{"t_sec": 0.0, "gain_db": 0.0}, {"t_sec": 2.0, "gain_db": 0.0}],
        }
        out, out_sr = audio_tracks.place([clip], {"audio4": {"waveform": src_wave, "sample_rate": sr}}, parts)
        self.assertEqual(out_sr, sr)
        # No sample should ever exceed 1.0 (no +6 dB double-add at boundary sample 42262)
        self.assertLessEqual(float(out.abs().max().item()), 1.0 + 1e-5)
        self.assertAlmostEqual(float(out[0, 42262].item()), 1.0, places=5)

    def test_render_clip_windows_matches_full_buffer_reference(self):
        audio_tracks, torch = self._import_audio_tracks_with_stubs()
        delivery = _load_delivery()

        def full_buffer_reference(wave, rate, clip, windows, range_first, range_last, span_start, span_end, target):
            clip_src_start = float(clip.get("source_start", 0.0) or 0.0)
            raw_dur = clip.get("duration")
            clip_dur = (
                float(raw_dur)
                if isinstance(raw_dur, (int, float)) and type(raw_dur) is not bool and float(raw_dur) > 0.0
                else None
            )
            gain_db = float(clip.get("gain_db", 0.0) or 0.0)
            fade_in_sec = float(clip.get("fade_in_sec", 0.0) or 0.0)
            fade_out_sec = float(clip.get("fade_out_sec", 0.0) or 0.0)
            volume_keyframes = clip.get("volume_keyframes")
            placement = clip.get("sample_clock")
            src = dict(waveform=wave, sample_rate=rate)
            clip_buf = torch.zeros_like(target)
            wrote = False
            for window in windows:
                win_start_sample = round(window["start"] * rate)
                win_end_sample = round((window["start"] + window["duration"]) * rate)
                seg_first = max(range_first, win_start_sample)
                seg_last = min(range_last, win_end_sample)
                if seg_last <= seg_first:
                    continue
                win_chunk = audio_tracks.samples(src, [window], seg_first, seg_last, placement)
                win_src_elapsed = float(window["source_start"]) - clip_src_start
                is_rev = bool(window.get("reverse"))
                if is_rev:
                    source_offset_sec = win_src_elapsed + (
                        float(window["start"]) + float(window["duration"]) - span_end
                    )
                else:
                    source_offset_sec = win_src_elapsed - (float(window["start"]) - span_start)
                win_chunk = delivery.apply_clip_mix_envelope(
                    win_chunk,
                    rate,
                    window_start_sec=seg_first / float(rate),
                    clip_start_sec=span_start,
                    clip_end_sec=span_end,
                    gain_db=gain_db,
                    fade_in_sec=fade_in_sec,
                    fade_out_sec=fade_out_sec,
                    volume_keyframes=volume_keyframes,
                    source_offset_sec=source_offset_sec,
                    reverse=is_rev,
                    keyframe_duration_sec=clip_dur,
                )
                clip_buf[:, seg_first - range_first : seg_last - range_first] = win_chunk
                wrote = True
            if wrote:
                target += clip_buf

        def assert_place_matches_reference(clips, sources, parts, *, loop_wrap=False):
            actual, actual_sr = audio_tracks.place(clips, sources, parts, loop_wrap=loop_wrap)
            with patch.object(audio_tracks, "_render_clip_windows", side_effect=full_buffer_reference):
                expected, expected_sr = audio_tracks.place(clips, sources, parts, loop_wrap=loop_wrap)
            self.assertEqual(actual_sr, expected_sr)
            self.assertTrue(torch.equal(actual, expected))

        # 1. Single-window stereo clip with gain, fades, and keyframes
        sr = 240
        src_stereo = torch.linspace(-0.8, 0.9, 2 * 6 * sr, dtype=torch.float32).reshape(1, 2, 6 * sr)
        single_parts = [{"frames": 144, "coverage": [{"box": "b1", "first": 0, "frames": 144}]}]
        single_clip = {
            "slot": "audio1",
            "start": 1.0,
            "source_start": 0.5,
            "duration": 3.0,
            "gain_db": -3.0,
            "fade_in_sec": 0.25,
            "fade_out_sec": 0.5,
            "volume_keyframes": [
                {"t_sec": 0.0, "gain_db": 0.0},
                {"t_sec": 1.5, "gain_db": -12.0},
                {"t_sec": 3.0, "gain_db": -2.0},
            ],
        }
        assert_place_matches_reference([single_clip], {"audio1": {"waveform": src_stereo, "sample_rate": sr}}, single_parts)

        # 2. Multi-window clip split across an inserted bridge + overlapping second clip
        bridge_parts = [
            {"frames": 48, "coverage": [{"box": "b1", "first": 0, "frames": 48}]},
            {"frames": 24, "coverage": []},
            {"frames": 48, "coverage": [{"box": "b2", "first": 0, "frames": 48}]},
        ]
        multi_clip = {
            "slot": "audio1",
            "start": 0.5,
            "source_start": 0.0,
            "duration": 3.5,
            "fade_in_sec": 0.2,
            "fade_out_sec": 0.2,
            "volume_keyframes": [{"t_sec": 0.0, "gain_db": 0.0}, {"t_sec": 2.0, "gain_db": -18.0}],
        }
        overlap_clip = {
            "slot": "audio2",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 5.0,
            "through_bridges": True,
            "gain_db": -6.0,
        }
        assert_place_matches_reference(
            [multi_clip, overlap_clip],
            {
                "audio1": {"waveform": src_stereo, "sample_rate": sr},
                "audio2": {"waveform": src_stereo * 0.5, "sample_rate": sr},
            },
            bridge_parts,
        )

        # 3. Reversed box-locked clip
        rev_parts = [
            {"frames": 96, "coverage": [{"box": "b1", "first": 0, "frames": 96, "reverse": True, "visible_frames": 96}]}
        ]
        rev_clip = {
            "slot": "audio1",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.0,
            "box_locked": True,
            "windows": [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}],
            "fade_in_sec": 0.2,
            "fade_out_sec": 0.2,
            "volume_keyframes": [{"t_sec": 0.0, "gain_db": 0.0}, {"t_sec": 1.0, "gain_db": -18.0}],
        }
        assert_place_matches_reference([rev_clip], {"audio1": {"waveform": src_stereo, "sample_rate": sr}}, rev_parts)

        # 4. Loop-wrap clip (non-zero range_first tail rendering)
        wrap_clip = {
            "slot": "audio1",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.5,
            "volume_keyframes": [{"t_sec": 0.0, "gain_db": 0.0}, {"t_sec": 3.5, "gain_db": -24.0}],
        }
        assert_place_matches_reference(
            [wrap_clip],
            {"audio1": {"waveform": src_stereo, "sample_rate": sr}},
            bridge_parts,
            loop_wrap=True,
        )

        # 5. 44.1 kHz adjacent boundary-overlap clip (last-window-wins overwrite)
        sr44 = 44100
        ramp44 = torch.linspace(0.25, 1.0, 3 * sr44, dtype=torch.float32).reshape(1, 1, 3 * sr44)
        parts44 = [
            {"frames": 7, "coverage": [{"box": "b1", "first": 0, "frames": 7}]},
            {"frames": 16, "coverage": [{"box": "b2", "first": 0, "frames": 16}]},
            {"frames": 25, "coverage": [{"box": "b3", "first": 0, "frames": 25}]},
        ]
        clip44 = {
            "slot": "audio4",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 2.0,
            "box_locked": True,
            "windows": [
                {"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 7 / 24.0},
                {"box": "b2", "offset": 0.0, "start": 7 / 24.0, "source_start": 7 / 24.0, "duration": 16 / 24.0},
                {"box": "b3", "offset": 0.0, "start": 23 / 24.0, "source_start": 23 / 24.0, "duration": 25 / 24.0},
            ],
            "volume_keyframes": [{"t_sec": 0.0, "gain_db": 0.0}, {"t_sec": 2.0, "gain_db": -6.0}],
        }
        assert_place_matches_reference([clip44], {"audio4": {"waveform": ramp44, "sample_rate": sr44}}, parts44)

        # 6. Out-of-range windows leave target untouched
        target_actual = torch.full((2, 100), 0.25, dtype=torch.float32)
        target_ref = target_actual.clone()
        oob_windows = [{"start": 10.0, "source_start": 0.0, "duration": 1.0}]
        audio_tracks._render_clip_windows(src_stereo[0], sr, single_clip, oob_windows, 0, 100, 10.0, 11.0, target_actual)
        full_buffer_reference(src_stereo[0], sr, single_clip, oob_windows, 0, 100, 10.0, 11.0, target_ref)
        self.assertTrue(torch.equal(target_actual, target_ref))

    def test_render_clip_windows_bounds_temp_buffer_to_clip_span(self):
        audio_tracks, torch = self._import_audio_tracks_with_stubs()
        sr = 4800
        total_samples = 60 * sr  # 60s timeline
        src_wave = torch.ones((2, 4 * sr), dtype=torch.float32) * 0.5
        clip = {"slot": "audio1", "start": 10.0, "source_start": 0.0, "duration": 3.0}

        class _TrackedTarget:
            def __init__(self, tensor):
                self._t = tensor
                self.shape = tensor.shape
                self.allocated_shapes = []

            def new_zeros(self, size, *args, **kwargs):
                self.allocated_shapes.append(tuple(size))
                return self._t.new_zeros(size, *args, **kwargs)

            def __getitem__(self, key):
                return self._t[key]

            def __setitem__(self, key, value):
                self._t[key] = value

        with patch.object(torch, "zeros_like", side_effect=AssertionError("torch.zeros_like must not be called")):
            # Single-window clip: no temporary clip buffer allocated
            single_target = _TrackedTarget(torch.zeros((2, total_samples), dtype=torch.float32))
            single_windows = [{"start": 10.0, "source_start": 0.0, "duration": 3.0}]
            audio_tracks._render_clip_windows(
                src_wave, sr, clip, single_windows, 0, total_samples, 10.0, 13.0, single_target
            )
            self.assertEqual(single_target.allocated_shapes, [])
            self.assertAlmostEqual(float(single_target._t[0, 10 * sr].item()), 0.5, places=5)
            self.assertAlmostEqual(float(single_target._t[0, 0].item()), 0.0, places=5)

            # Multi-window clip: temporary buffer width equals clip active span, not target.shape[-1]
            multi_target = _TrackedTarget(torch.zeros((2, total_samples), dtype=torch.float32))
            multi_windows = [
                {"start": 10.0, "source_start": 0.0, "duration": 1.0},
                {"start": 12.0, "source_start": 1.0, "duration": 1.0},
            ]
            audio_tracks._render_clip_windows(
                src_wave, sr, clip, multi_windows, 0, total_samples, 10.0, 13.0, multi_target
            )
            expected_span = 3 * sr  # [10.0s, 13.0s)
            self.assertEqual(multi_target.allocated_shapes, [(2, expected_span)])
            self.assertLess(multi_target.allocated_shapes[0][1], total_samples)
            self.assertAlmostEqual(float(multi_target._t[0, 10 * sr].item()), 0.5, places=5)
            self.assertAlmostEqual(float(multi_target._t[0, 11 * sr].item()), 0.0, places=5)
            self.assertAlmostEqual(float(multi_target._t[0, 12 * sr].item()), 0.5, places=5)

            # Out-of-range windows: no temporary buffer allocated
            oob_target = _TrackedTarget(torch.zeros((2, total_samples), dtype=torch.float32))
            oob_windows = [{"start": 70.0, "source_start": 0.0, "duration": 2.0}]
            audio_tracks._render_clip_windows(
                src_wave, sr, clip, oob_windows, 0, total_samples, 70.0, 72.0, oob_target
            )
            self.assertEqual(oob_target.allocated_shapes, [])

            # End-to-end place() never invokes torch.zeros_like
            parts = [{"frames": 60 * 24, "coverage": [{"box": "b1", "first": 0, "frames": 60 * 24}]}]
            out, out_sr = audio_tracks.place(
                [clip], {"audio1": {"waveform": src_wave.unsqueeze(0), "sample_rate": sr}}, parts
            )
            self.assertEqual(out_sr, sr)
            self.assertEqual(tuple(out.shape), (2, total_samples))
            self.assertAlmostEqual(float(out[0, 10 * sr].item()), 0.5, places=5)


if __name__ == "__main__":
    unittest.main()
