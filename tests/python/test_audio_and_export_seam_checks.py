"""Tests for live audio seam checks, chromatic/white-balance boundary shifts,
post-export bounded window verification, and backward-compatible checks.json persistence.
"""

import json
import os
import tempfile
import unittest
from fractions import Fraction
from types import SimpleNamespace
from unittest import mock

import av
import numpy as np
import torch

from h3_continuity import (
    box_checks,
    check_frames,
    export_seams,
    media,
    seam_checks,
    store,
    story_check,
    timeline as rules,
)

H, W = 64, 64


def _solid(r, g, b):
    arr = np.empty((H, W, 3), dtype=np.uint8)
    arr[..., 0] = int(np.clip(r, 0, 255))
    arr[..., 1] = int(np.clip(g, 0, 255))
    arr[..., 2] = int(np.clip(b, 0, 255))
    return arr


def _write_test_mp4(path, frames, *, fps=24, audio=None, sample_rate=24000):
    """Write a small synthetic MP4 with RGB frames and optional float32 [C, S] audio."""
    with av.open(path, mode="w") as container:
        vstream = container.add_stream("libx264", rate=Fraction(fps))
        vstream.width = frames[0].shape[1]
        vstream.height = frames[0].shape[0]
        vstream.pix_fmt = "yuv420p"
        vstream.options = {"crf": "14", "preset": "ultrafast"}
        vstream.codec_context.max_b_frames = 0

        astream = None
        if audio is not None:
            ch = audio.shape[0]
            layout = "mono" if ch == 1 else "stereo"
            astream = container.add_stream("aac", rate=int(sample_rate), layout=layout)

        for idx, rgb in enumerate(frames):
            vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            vf = vf.reformat(format="yuv420p")
            vf.pts = idx
            vf.time_base = Fraction(1, fps)
            for pkt in vstream.encode(vf):
                container.mux(pkt)
        for pkt in vstream.encode(None):
            container.mux(pkt)

        if astream is not None:
            af = av.AudioFrame.from_ndarray(
                np.ascontiguousarray(audio.astype(np.float32)),
                format="fltp",
                layout="mono" if audio.shape[0] == 1 else "stereo",
            )
            af.sample_rate = int(sample_rate)
            af.pts = 0
            for pkt in astream.encode(af):
                container.mux(pkt)
            for pkt in astream.encode(None):
                container.mux(pkt)


def _sine_wave(n_samples, sr, *, freq=440.0, amp=0.2, phase=0.0, channels=1):
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    sig = (amp * np.sin(2.0 * np.pi * freq * t + phase)).astype(np.float32)
    return np.repeat(sig[None, :], channels, axis=0)


class ChromaAndWhiteBalanceTest(unittest.TestCase):
    def test_adjacent_chroma_step_catches_equal_luma_white_balance_shift(self):
        # Neutral gray (luma ~ 128) vs warm yellow-red tint with almost identical Rec.709 luma (~128).
        neutral = _solid(128, 128, 128)
        warm = _solid(166, 122, 76)  # 0.2126*166 + 0.7152*122 + 0.0722*76 = 128.03
        luma_step = check_frames.adjacent_luma_step([neutral] * 3, [warm] * 4, fps=24)
        chroma = check_frames.adjacent_chroma_step([neutral] * 3, [warm] * 4, fps=24)
        self.assertLess(abs(luma_step), check_frames.LIGHTNESS_STEP)
        self.assertTrue(chroma["flagged"])
        self.assertEqual(chroma["direction"], "warmer")
        self.assertGreater(chroma["delta_ab"], check_frames.CHROMA_STEP)
        self.assertGreater(chroma["wb_shift"], check_frames.WB_SHIFT_THRESHOLD)

        # Matching neutral frames do not flag.
        clean = check_frames.adjacent_chroma_step([neutral] * 3, [neutral] * 4, fps=24)
        self.assertFalse(clean["flagged"])
        self.assertAlmostEqual(clean["delta_ab"], 0.0, places=2)


class LiveAudioSeamChecksTest(unittest.TestCase):
    def _make_two_box_ctx(self, folder, *, sr1=24000, sr2=24000, ctx_frames=12):
        b1 = rules.Box(id="b1", frames=24, prompt="", cut=False, seed=1, first="", last="", new_scene=False)
        b2 = rules.Box(id="b2", frames=24, prompt="", cut=False, seed=2, first="", last="", new_scene=False)
        tl = rules.Timeline(prompt="", boxes=[b1, b2])
        entries = {
            "b1": {
                "stem": "seg_001",
                "index": 1,
                "frames": 24,
                "played": 24,
                "context_frames": 0,
                "audio_sample_rate": sr1,
                "video": {"file": "b1.mp4", "fps": 24, "frames": 24},
                "timeline": {"box": "b1", "layout": "L1"},
                "created": "2026-12-27T10:00:00",
            },
            "b2": {
                "stem": "seg_002",
                "index": 2,
                "frames": 24 + ctx_frames,
                "played": 24,
                "context_frames": ctx_frames,
                "carried_audio": True,
                "audio_sample_rate": sr2,
                "video": {"file": "b2.mp4", "fps": 24, "frames": 24},
                "timeline": {"box": "b2", "layout": "L2"},
                "created": "2026-12-27T10:01:00",
            },
        }
        return SimpleNamespace(folder=folder, timeline=tl, rendered=entries), entries

    def test_live_check_detects_loudness_jump_click_and_overlap_lag(self):
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            ctx, entries = self._make_two_box_ctx(tmp, sr1=sr, sr2=sr, ctx_frames=12)
            # Touch dummy safetensors paths so os.path.isfile succeeds.
            for e in entries.values():
                open(store._latent_path(tmp, e), "wb").close()

            # Build broadband noise so overlap_lag has a sharp unique correlation peak.
            rng = np.random.default_rng(42)
            n1 = sr  # 24 frames = 1.0s
            overlap_n = sr // 2  # 12 frames = 0.5s
            n2_played = sr  # 24 frames = 1.0s
            w1 = (rng.normal(0.0, 0.05, (1, n1))).astype(np.float32)
            # Delayed overlap by 20 ms (+480 samples) inside w2[:overlap_n], plus +12 dB loudness jump and click at join.
            delay_s = int(round(0.020 * sr))
            ref_ov = w1[:, -overlap_n:]
            rep_ov = np.zeros_like(ref_ov)
            rep_ov[:, delay_s:] = ref_ov[:, :-delay_s]
            w2_played = (rng.normal(0.0, 0.25, (1, n2_played))).astype(np.float32)
            w1[:, -1] = -0.45
            w2_played[:, 0] = 0.45  # sample_jump = 0.90 >> 0.25
            w2 = np.concatenate([rep_ov, w2_played], axis=-1)

            waves = {"seg_001": torch.from_numpy(w1), "seg_002": torch.from_numpy(w2)}
            frame = _solid(120, 120, 120)

            def fake_read(path, indices):
                return {idx: frame for idx in indices}

            with mock.patch.object(media, "read_frames", side_effect=fake_read), \
                 mock.patch.object(store, "load_waveform", side_effect=lambda f, e: waves[e["stem"]]):
                metrics = story_check._continuity_metrics(ctx, 1, entries["b2"], [frame, frame])

            self.assertEqual(metrics["stage"], "raw")
            self.assertEqual(metrics["audio_join"]["status"], "ok")
            self.assertGreater(metrics["audio_join"]["rms_step_db"], seam_checks.AUDIO_RMS_STEP_DB)
            self.assertGreater(metrics["audio_join"]["sample_jump"], seam_checks.AUDIO_SAMPLE_JUMP)
            self.assertEqual(metrics["overlap_lag"]["status"], "ok")
            self.assertAlmostEqual(metrics["overlap_lag"]["delay_ms"], 20.0, delta=1.0)
            kinds = {i["kind"] for i in metrics["raw"]["issues"]}
            self.assertIn("audio_loudness", kinds)
            self.assertIn("audio_click", kinds)
            self.assertIn("audio_lag", kinds)

    def test_missing_waveform_and_sample_rate_mismatch_degrade_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = _solid(120, 120, 120)
            fake_read = lambda path, indices: {idx: frame for idx in indices}

            # Case 1: Mismatched sample rates.
            ctx, entries = self._make_two_box_ctx(tmp, sr1=24000, sr2=48000)
            with mock.patch.object(media, "read_frames", side_effect=fake_read):
                metrics = story_check._continuity_metrics(ctx, 1, entries["b2"], [frame, frame])
            self.assertEqual(metrics["audio_join"]["status"], "unavailable")
            self.assertIn("differs", metrics["audio_join"]["reason"])
            self.assertEqual(metrics["overlap_lag"]["status"], "unavailable")
            self.assertEqual(metrics["warnings"], [])

            # Case 2: Missing waveform file on disk.
            ctx2, entries2 = self._make_two_box_ctx(tmp, sr1=24000, sr2=24000)
            with mock.patch.object(media, "read_frames", side_effect=fake_read):
                metrics2 = story_check._continuity_metrics(ctx2, 1, entries2["b2"], [frame, frame])
            self.assertEqual(metrics2["audio_join"]["status"], "unavailable")
            self.assertEqual(metrics2["overlap_lag"]["status"], "unavailable")
            self.assertEqual(metrics2["warnings"], [])


class PostExportVerificationTest(unittest.TestCase):
    def test_clean_export_passes_and_resolves_raw_exposure_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            fps = 24
            # 2 seconds total: seam at frame 24 (t = 1.0 s).
            frames = [_solid(120, 120, 120) for _ in range(48)]
            audio = _sine_wave(2 * sr, sr, freq=220.0, amp=0.15)
            mp4 = os.path.join(tmp, "seq_full.mp4")
            _write_test_mp4(mp4, frames, fps=fps, audio=audio, sample_rate=sr)

            entry2 = {"timeline": {"box": "b2", "layout": "L2"}, "created": "2026-12-27T10:01:00"}
            # Save a pre-existing raw check with an exposure jump warning.
            raw_rec = box_checks.record(entry2, "qwen-vl", [], None)
            raw_rec["continuity"] = {
                "stage": "raw",
                "previous_box": "b1",
                "adjacent_luma_step": 7.5,
                "raw": {
                    "stage": "raw",
                    "adjacent_luma_step": 7.5,
                    "issues": [
                        {
                            "stage": "raw",
                            "category": "video",
                            "kind": "exposure_jump",
                            "message": "exposure jumped 7.5 L* brighter from box 1",
                        }
                    ],
                    "warnings": ["exposure jumped 7.5 L* brighter from box 1"],
                },
                "warnings": ["exposure jumped 7.5 L* brighter from box 1"],
            }
            box_checks.save(tmp, "b2", raw_rec)

            boundaries = [{
                "box_id": "b2",
                "box_index": 2,
                "previous_box": "b1",
                "previous_index": 1,
                "boundary_frame": 24,
                "boundary_sec": 1.0,
                "same_scene": True,
                "continuous": True,
            }]
            results, meta = export_seams.verify_and_save(
                tmp, mp4, boundaries, export_kind="full_video", entries_by_box={"b2": entry2}
            )
            self.assertEqual(meta["status"], "ok")
            self.assertEqual(results["b2"]["status"], "ok")
            self.assertEqual(results["b2"]["warnings"], [])

            loaded = box_checks.load(tmp)["b2"]
            cont = loaded["continuity"]
            self.assertEqual(cont["stage"], "export")
            self.assertEqual(cont["warnings"], [])
            self.assertEqual(
                cont["export"]["resolved_raw_warnings"],
                ["exposure jumped 7.5 L* brighter from box 1"],
            )

    def test_injected_export_defects_trigger_export_stage_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            fps = 24
            # Inject exposure jump + warm color shift at frame 24 AND +12 dB audio loudness jump at t = 1.0 s.
            frames = [_solid(100, 100, 100) for _ in range(24)] + [_solid(210, 150, 95) for _ in range(24)]
            a1 = _sine_wave(sr, sr, freq=220.0, amp=0.05)
            a2 = _sine_wave(sr, sr, freq=220.0, amp=0.35)
            audio = np.concatenate([a1, a2], axis=-1)
            mp4 = os.path.join(tmp, "seq_full.mp4")
            _write_test_mp4(mp4, frames, fps=fps, audio=audio, sample_rate=sr)

            entry2 = {"timeline": {"box": "b2", "layout": "L2"}, "created": "2026-12-27T10:01:00"}
            boundaries = [{
                "box_id": "b2",
                "box_index": 2,
                "previous_box": "b1",
                "previous_index": 1,
                "boundary_frame": 24,
                "boundary_sec": 1.0,
                "same_scene": True,
                "continuous": True,
            }]
            results, meta = export_seams.verify_and_save(
                tmp, mp4, boundaries, export_kind="full_video", entries_by_box={"b2": entry2}
            )
            self.assertEqual(meta["status"], "ok")
            kinds = {item["kind"] for item in results["b2"]["issues"]}
            self.assertIn("exposure_jump", kinds)
            self.assertIn("chroma_shift", kinds)
            self.assertIn("audio_loudness", kinds)

            loaded = box_checks.load(tmp)["b2"]
            self.assertTrue(loaded.get("export_only"))
            self.assertEqual(loaded["continuity"]["export"]["stage"], "export")
            self.assertGreaterEqual(len(loaded["continuity"]["warnings"]), 3)

    def test_corrupt_export_never_raises_and_records_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "broken.mp4")
            with open(bad, "wb") as f:
                f.write(b"not a valid mp4 stream")
            entry2 = {"timeline": {"box": "b2", "layout": "L2"}, "created": "2026-12-27T10:01:00"}
            boundaries = [{
                "box_id": "b2",
                "box_index": 2,
                "previous_box": "b1",
                "previous_index": 1,
                "boundary_frame": 24,
                "boundary_sec": 1.0,
                "same_scene": True,
                "continuous": True,
            }]
            results, meta = export_seams.verify_and_save(
                tmp, bad, boundaries, export_kind="full_video", entries_by_box={"b2": entry2}
            )
            self.assertEqual(meta["status"], "unavailable")
            self.assertEqual(results["b2"]["status"], "unavailable")
            loaded = box_checks.load(tmp)["b2"]
            self.assertEqual(loaded["continuity"]["export"]["status"], "unavailable")
            self.assertEqual(loaded["continuity"]["warnings"], [])

    def test_live_check_reads_existing_current_stitched_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            # Stitched export has clean blended frames (no exposure jump).
            frames = [_solid(120, 120, 120) for _ in range(48)]
            audio = _sine_wave(2 * sr, sr, freq=220.0, amp=0.15)
            mp4 = os.path.join(tmp, "seq_full.mp4")
            _write_test_mp4(mp4, frames, fps=24, audio=audio, sample_rate=sr)
            with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as handle:
                json.dump({"segments": [], "full_video": {"file": "seq_full.mp4"}}, handle)

            b1 = rules.Box(id="b1", frames=24, prompt="", cut=False, seed=1, first="", last="", new_scene=False)
            b2 = rules.Box(id="b2", frames=24, prompt="", cut=False, seed=2, first="", last="", new_scene=False)
            tl = rules.Timeline(prompt="", boxes=[b1, b2])
            entries = {
                "b1": {"video": {"file": "b1.mp4", "fps": 24, "frames": 24}, "played": 24, "context_frames": 0},
                "b2": {"video": {"file": "b2.mp4", "fps": 24, "frames": 24}, "played": 24, "context_frames": 5},
            }
            # Raw clips have a big exposure jump (+10 L*), which the stitched export resolved!
            raw_b1 = _solid(100, 100, 100)
            raw_b2 = _solid(160, 160, 160)
            fake_read = lambda path, indices: {idx: (raw_b1 if path.endswith("b1.mp4") else raw_b2) for idx in indices}
            ctx = SimpleNamespace(folder=tmp, timeline=tl, rendered=entries)
            with mock.patch.object(media, "read_frames", side_effect=fake_read):
                metrics = story_check._continuity_metrics(ctx, 1, entries["b2"], [raw_b2, raw_b2])

            self.assertEqual(metrics["stage"], "export")
            self.assertEqual(metrics["export"]["status"], "ok")
            self.assertEqual(metrics["warnings"], [])
            self.assertTrue(
                any("exposure jumped" in w for w in metrics["export"]["resolved_raw_warnings"]),
                metrics["export"],
            )

    def test_backward_compatible_checks_json_loading(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = {
                "version": 1,
                "boxes": {
                    "b1": {
                        "layout": "L1",
                        "created": "2026-10-01T12:00:00",
                        "checked": "2026-10-01T12:01:00",
                        "model": "qwen-vl",
                        "problems": [],
                        "drift": None,
                        "continuity": {"warnings": ["exposure jumped 5.2 L* darker from box 1"]},
                    }
                },
            }
            with open(os.path.join(tmp, box_checks.FILE), "w", encoding="utf-8") as handle:
                json.dump(legacy, handle)
            loaded = box_checks.load(tmp)
            self.assertIn("b1", loaded)
            entry = {"timeline": {"layout": "L1"}, "created": "2026-10-01T12:00:00", "video": {"file": "b1.mp4"}}
            st = box_checks.status(loaded["b1"], entry)
            self.assertEqual(st["continuity"]["warnings"], ["exposure jumped 5.2 L* darker from box 1"])

    def test_boundary_builders_for_ordered_parts_track_rows_and_continuous_entries(self):
        b1 = rules.Box(id="b1", frames=24, prompt="", cut=False, seed=1, first="", last="", new_scene=False)
        b2 = rules.Box(id="b2", frames=24, prompt="", cut=False, seed=2, first="", last="", new_scene=False)
        b3 = rules.Box(id="b3", frames=24, prompt="", cut=True, seed=3, first="", last="", new_scene=True)
        tl = rules.Timeline(prompt="", boxes=[b1, b2, b3])

        ordered = [
            ({"index": 1, "timeline": {"box": "b1"}, "context_frames": 0}, 0, 24, 24),
            ({"index": 2, "timeline": {"box": "b2"}, "context_frames": 5}, 0, 24, 24),
            ({"index": 3, "timeline": {"box": "b3"}, "context_frames": 0}, 0, 24, 24),
        ]
        ob = export_seams.boundaries_from_ordered_parts(ordered, timeline=tl)
        self.assertEqual(len(ob), 2)
        self.assertEqual(ob[0]["box_id"], "b2")
        self.assertTrue(ob[0]["continuous"])
        self.assertTrue(ob[0]["same_scene"])
        self.assertAlmostEqual(ob[0]["boundary_sec"], 1.0)
        self.assertEqual(ob[1]["box_id"], "b3")
        self.assertFalse(ob[1]["continuous"])
        self.assertFalse(ob[1]["same_scene"])
        self.assertAlmostEqual(ob[1]["boundary_sec"], 2.0)

        rows = [
            {"bridgeId": None, "sources": [{"id": "b1", "weight": 1}]},
            {"bridgeId": None, "sources": [{"id": "b2", "weight": 1}]},
            {"bridgeId": None, "sources": [{"id": "b3", "weight": 1}]},
        ]
        tb = export_seams.boundaries_from_track_rows(rows, [48, 48, 48], tl, out_fps=48.0)
        self.assertEqual(len(tb), 2)
        self.assertEqual(tb[0]["boundary_frame"], 48)
        self.assertAlmostEqual(tb[0]["boundary_sec"], 1.0)
        self.assertEqual(tb[1]["boundary_frame"], 96)
        self.assertAlmostEqual(tb[1]["boundary_sec"], 2.0)

        cont_entries = [
            {"index": 1, "played": 24, "context_frames": 0, "timeline": {"box": "b1"}},
            {"index": 2, "played": 24, "context_frames": 5, "timeline": {"box": "b2"}},
            {"index": 3, "played": 24, "context_frames": 0, "timeline": {"box": "b3", "cut": True, "new_scene": True}},
        ]
        cb = export_seams.boundaries_from_continuous_entries(cont_entries, scene_start_indices={1, 3})
        self.assertEqual(len(cb), 2)
        self.assertTrue(cb[0]["continuous"])
        self.assertFalse(cb[1]["continuous"])
        self.assertFalse(cb[1]["same_scene"])

    def test_bounded_seek_window_on_longer_export_detects_late_seam_defect(self):
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            fps = 24
            # 120 frames (5.0 s) so boundary at frame 96 (4.0 s) triggers keyframe seek (> _SEEK_GAP_FRAMES).
            frames = [_solid(110, 110, 110) for _ in range(96)] + [_solid(195, 195, 195) for _ in range(24)]
            audio = _sine_wave(5 * sr, sr, freq=220.0, amp=0.15)
            mp4 = os.path.join(tmp, "long_export.mp4")
            _write_test_mp4(mp4, frames, fps=fps, audio=audio, sample_rate=sr)

            boundaries = [{
                "box_id": "b5",
                "box_index": 5,
                "previous_box": "b4",
                "previous_index": 4,
                "boundary_frame": 96,
                "boundary_sec": 4.0,
                "same_scene": True,
                "continuous": True,
            }]
            results, meta = export_seams.verify_export_seams(mp4, boundaries, export_kind="full_video")
            self.assertEqual(meta["status"], "ok")
            self.assertEqual(results["b5"]["status"], "ok")
            kinds = {i["kind"] for i in results["b5"]["issues"]}
            self.assertIn("exposure_jump", kinds)

    def test_synthetic_audio_click_in_stitched_export_triggers_audio_click_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            fps = 24
            frames = [_solid(120, 120, 120) for _ in range(48)]
            # Construct a clean constant DC-step click at exact boundary t = 1.0 s in lossless FLAC/MKV.
            a1 = np.full((1, sr), -0.45, dtype=np.float32)
            a2 = np.full((1, sr), 0.45, dtype=np.float32)
            audio = np.concatenate([a1, a2], axis=-1)
            mkv = os.path.join(tmp, "click_export.mkv")
            with av.open(mkv, mode="w") as container:
                vstream = container.add_stream("libx264", rate=Fraction(fps))
                vstream.width = W
                vstream.height = H
                vstream.pix_fmt = "yuv420p"
                vstream.options = {"crf": "14", "preset": "ultrafast"}
                vstream.codec_context.max_b_frames = 0
                astream = container.add_stream("pcm_s16le", rate=sr, layout="mono")
                for idx, rgb in enumerate(frames):
                    vf = av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p")
                    vf.pts = idx
                    vf.time_base = Fraction(1, fps)
                    for pkt in vstream.encode(vf):
                        container.mux(pkt)
                for pkt in vstream.encode(None):
                    container.mux(pkt)
                pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
                af = av.AudioFrame.from_ndarray(np.ascontiguousarray(pcm), format="s16", layout="mono")
                af.sample_rate = sr
                af.pts = 0
                for pkt in astream.encode(af):
                    container.mux(pkt)
                for pkt in astream.encode(None):
                    container.mux(pkt)

            boundaries = [{
                "box_id": "b2",
                "box_index": 2,
                "previous_box": "b1",
                "previous_index": 1,
                "boundary_frame": 24,
                "boundary_sec": 1.0,
                "same_scene": True,
                "continuous": True,
            }]
            results, meta = export_seams.verify_export_seams(mkv, boundaries, export_kind="delivery_video")
            self.assertEqual(meta["status"], "ok")
            kinds = {i["kind"] for i in results["b2"]["issues"]}
            self.assertIn("audio_click", kinds)
            self.assertGreater(results["b2"]["audio_join"]["sample_jump"], seam_checks.AUDIO_SAMPLE_JUMP)

    def test_verify_current_export_seam_resolves_cut_transitions_list_and_gates_visual_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            frames = [_solid(100, 100, 100) for _ in range(24)] + [_solid(195, 195, 195) for _ in range(24)]
            audio = _sine_wave(2 * sr, sr, freq=220.0, amp=0.15)
            mp4 = os.path.join(tmp, "seq_full.mp4")
            _write_test_mp4(mp4, frames, fps=24, audio=audio, sample_rate=sr)
            with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as handle:
                json.dump({"segments": [], "full_video": {"file": "seq_full.mp4"}}, handle)

            b1 = rules.Box(id="b1", frames=24, prompt="", cut=False, seed=1, first="", last="", new_scene=False)
            b2 = rules.Box(id="b2", frames=24, prompt="", cut=True, seed=2, first="", last="", new_scene=False)
            entries = {
                "b1": {"video": {"file": "b1.mp4", "fps": 24, "frames": 24}, "played": 24, "context_frames": 0},
                "b2": {"video": {"file": "b2.mp4", "fps": 24, "frames": 24}, "played": 24, "context_frames": 0},
            }

            # Active visual transition in Timeline.cut_transitions list suppresses video seam warnings.
            tl_active = rules.Timeline(
                prompt="",
                boxes=[b1, b2],
                cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12}],
            )
            ctx_active = SimpleNamespace(folder=tmp, timeline=tl_active, rendered=entries)
            res_active = story_check._verify_current_export_seam(ctx_active, 1, 0, same_scene=True, continuous=False)
            self.assertIsNotNone(res_active)
            self.assertEqual(res_active.get("transition"), "cross_dissolve")
            self.assertNotIn("exposure_jump", {i["kind"] for i in res_active["issues"]})

            # Bypassed transition must NOT suppress video seam checks.
            tl_bypass = rules.Timeline(
                prompt="",
                boxes=[b1, b2],
                cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 12, "bypass": True}],
            )
            ctx_bypass = SimpleNamespace(folder=tmp, timeline=tl_bypass, rendered=entries)
            res_bypass = story_check._verify_current_export_seam(ctx_bypass, 1, 0, same_scene=True, continuous=False)
            self.assertIsNotNone(res_bypass)
            self.assertNotIn("transition", res_bypass)
            self.assertIn("exposure_jump", {i["kind"] for i in res_bypass["issues"]})

            # 0-frame transition must NOT suppress video seam checks.
            tl_zero = rules.Timeline(
                prompt="",
                boxes=[b1, b2],
                cut_transitions=[{"before": "b2", "type": "cross_dissolve", "frames": 0}],
            )
            ctx_zero = SimpleNamespace(folder=tmp, timeline=tl_zero, rendered=entries)
            res_zero = story_check._verify_current_export_seam(ctx_zero, 1, 0, same_scene=True, continuous=False)
            self.assertIsNotNone(res_zero)
            self.assertNotIn("transition", res_zero)
            self.assertIn("exposure_jump", {i["kind"] for i in res_zero["issues"]})

    def test_bypassed_and_zero_frame_transitions_do_not_suppress_export_video_seam_checks(self):
        b1 = rules.Box(id="b1", frames=24, prompt="", cut=False, seed=1, first="", last="", new_scene=False)
        b2 = rules.Box(id="b2", frames=24, prompt="", cut=True, seed=2, first="", last="", new_scene=False)
        b3 = rules.Box(id="b3", frames=24, prompt="", cut=True, seed=3, first="", last="", new_scene=False)
        b4 = rules.Box(id="b4", frames=24, prompt="", cut=True, seed=4, first="", last="", new_scene=False)
        b5 = rules.Box(id="b5", frames=24, prompt="", cut=True, seed=5, first="", last="", new_scene=False)
        tl = rules.Timeline(prompt="", boxes=[b1, b2, b3, b4, b5])

        tr_active = {"before": "b2", "type": "cross_dissolve", "frames": 12}
        tr_bypass = {"before": "b3", "type": "cross_dissolve", "frames": 12, "bypass": True}
        tr_zero = {"before": "b4", "type": "cross_dissolve", "frames": 0}
        tr_audio_only = {"before": "b5", "type": "none", "frames": 0, "audio_crossfade": 12}

        ordered = [
            ({"index": 1, "timeline": {"box": "b1"}, "context_frames": 0}, 0, 24, 24),
            ({"index": 2, "timeline": {"box": "b2"}, "context_frames": 0}, 0, 24, 24),
            ({"index": 3, "timeline": {"box": "b3"}, "context_frames": 0}, 0, 24, 24),
            ({"index": 4, "timeline": {"box": "b4"}, "context_frames": 0}, 0, 24, 24),
            ({"index": 5, "timeline": {"box": "b5"}, "context_frames": 0}, 0, 24, 24),
        ]
        ob = export_seams.boundaries_from_ordered_parts(
            ordered,
            timeline=tl,
            transitions=[None, tr_active, tr_bypass, tr_zero, tr_audio_only],
        )
        self.assertEqual([b["transition"] for b in ob], ["cross_dissolve", None, None, None])

        rows = [
            {"bridgeId": None, "sources": [{"id": "b1", "weight": 1}]},
            {"bridgeId": None, "sources": [{"id": "b2", "weight": 1}]},
            {"bridgeId": None, "sources": [{"id": "b3", "weight": 1}]},
            {"bridgeId": None, "sources": [{"id": "b4", "weight": 1}]},
            {"bridgeId": None, "sources": [{"id": "b5", "weight": 1}]},
        ]
        tb = export_seams.boundaries_from_track_rows(
            rows,
            [24, 24, 24, 24, 24],
            tl,
            out_fps=24.0,
            tr_by_box={"b2": tr_active, "b3": tr_bypass, "b4": tr_zero, "b5": tr_audio_only},
        )
        self.assertEqual([b["transition"] for b in tb], ["cross_dissolve", None, None, None])

        # Verify end-to-end against a real stitched export with exposure jumps at every boundary.
        with tempfile.TemporaryDirectory() as tmp:
            sr = 24000
            colors = [_solid(80, 80, 80), _solid(180, 180, 180), _solid(80, 80, 80), _solid(180, 180, 180), _solid(80, 80, 80)]
            frames = [c for c in colors for _ in range(24)]
            audio = _sine_wave(5 * sr, sr, freq=220.0, amp=0.15)
            mp4 = os.path.join(tmp, "tr_gate.mp4")
            _write_test_mp4(mp4, frames, fps=24, audio=audio, sample_rate=sr)

            for built in (ob, tb):
                results, meta = export_seams.verify_export_seams(mp4, built, export_kind="full_video")
                self.assertEqual(meta["status"], "ok")
                # Active visual transition suppresses video seam checks.
                self.assertNotIn("exposure_jump", {i["kind"] for i in results["b2"]["issues"]})
                # Bypassed, 0-frame, and audio-only transitions must NOT suppress video seam checks.
                for box_id in ("b3", "b4", "b5"):
                    self.assertIn("exposure_jump", {i["kind"] for i in results[box_id]["issues"]}, box_id)

    def test_continuous_boundaries_same_scene_new_scene_and_broken_chain_continuations(self):
        from h3_continuity import continuous_decode

        b1 = rules.Box(id="b1", frames=24, prompt="", cut=False, seed=1, first="", last="", new_scene=False)
        b2 = rules.Box(id="b2", frames=24, prompt="", cut=True, seed=2, first="", last="", new_scene=False)
        b3 = rules.Box(id="b3", frames=24, prompt="", cut=False, seed=3, first="", last="", new_scene=False)
        b4 = rules.Box(id="b4", frames=24, prompt="", cut=False, seed=4, first="", last="", new_scene=False)
        b5 = rules.Box(id="b5", frames=24, prompt="", cut=False, seed=5, first="", last="", new_scene=False)
        b6 = rules.Box(id="b6", frames=24, prompt="", cut=True, seed=6, first="", last="", new_scene=True)
        tl = rules.Timeline(prompt="", boxes=[b1, b2, b3, b4, b5, b6])

        # Build entries that trigger every partition_scenes split condition:
        # - seg 2: same-scene cut (ctx=0, cut=True, new_scene=False)
        # - seg 3: trim_break continuation (prev played 20 != 24 full new, ctx=22)
        # - seg 4: lineage_break continuation (carried_from != prev created, ctx=22)
        # - seg 5: res_break continuation (latent_width changed, ctx=22)
        # - seg 6: genuine new-scene cut (ctx=0, cut=True, new_scene=True)
        entries = [
            {
                "index": 1, "frames": 24, "played": 24, "context_frames": 0,
                "created": "2026-12-27T10:00:01", "latent_width": 32, "latent_height": 18,
                "timeline": {"box": "b1", "cut": False, "new_scene": False},
            },
            {
                "index": 2, "frames": 24, "played": 20, "context_frames": 0,
                "created": "2026-12-27T10:00:02", "latent_width": 32, "latent_height": 18,
                "timeline": {"box": "b2", "cut": True, "new_scene": False},
            },
            {
                "index": 3, "frames": 46, "played": 24, "context_frames": 22,
                "created": "2026-12-27T10:00:03", "carried_from": "2026-12-27T10:00:02",
                "latent_width": 32, "latent_height": 18,
                "timeline": {"box": "b3", "cut": False, "new_scene": False},
            },
            {
                "index": 4, "frames": 46, "played": 24, "context_frames": 22,
                "created": "2026-12-27T10:00:04", "carried_from": "2026-12-27T09:59:59",
                "latent_width": 32, "latent_height": 18,
                "timeline": {"box": "b4", "cut": False, "new_scene": False},
            },
            {
                "index": 5, "frames": 46, "played": 24, "context_frames": 22,
                "created": "2026-12-27T10:00:05", "carried_from": "2026-12-27T10:00:04",
                "latent_width": 40, "latent_height": 22,
                "timeline": {"box": "b5", "cut": False, "new_scene": False},
            },
            {
                "index": 6, "frames": 24, "played": 24, "context_frames": 0,
                "created": "2026-12-27T10:00:06", "latent_width": 40, "latent_height": 22,
                "timeline": {"box": "b6", "cut": True, "new_scene": True},
            },
        ]
        runs = continuous_decode.partition_scenes(entries)
        scene_start_indices = {int(s.entries[0]["index"]) for s in runs if s.entries}
        self.assertEqual(scene_start_indices, {1, 2, 3, 4, 5, 6})

        expected = {
            "b2": (True, False),   # same-scene cut
            "b3": (True, True),    # trim_break continuation
            "b4": (True, True),    # lineage_break continuation
            "b5": (True, True),    # res_break continuation
            "b6": (False, False),  # genuine new-scene cut
        }

        # 1. Timeline-backed export (Studio)
        tb = export_seams.boundaries_from_continuous_entries(
            entries, timeline=tl, scene_start_indices=scene_start_indices
        )
        self.assertEqual({b["box_id"]: (b["same_scene"], b["continuous"]) for b in tb}, expected)

        # 2. Manifest-only export (standalone H3C_ExportContinuousLatent)
        mb = export_seams.boundaries_from_continuous_entries(
            entries, scene_start_indices=scene_start_indices
        )
        self.assertEqual({b["box_id"]: (b["same_scene"], b["continuous"]) for b in mb}, expected)

        # 3. Timeline takes precedence over stale/missing manifest flags
        stale_entries = [
            {"index": 1, "played": 24, "context_frames": 0, "timeline": {"box": "b1"}},
            {"index": 2, "played": 20, "context_frames": 0, "timeline": {"box": "b2", "cut": True, "new_scene": True}},
            {"index": 3, "played": 24, "context_frames": 22, "timeline": {"box": "b3", "cut": True, "new_scene": True}},
            {"index": 6, "played": 24, "context_frames": 0, "timeline": {"box": "b6"}},
        ]
        pb = export_seams.boundaries_from_continuous_entries(
            stale_entries, timeline=tl, scene_start_indices={1, 2, 3, 6}
        )
        self.assertEqual(
            {b["box_id"]: (b["same_scene"], b["continuous"]) for b in pb},
            {"b2": (True, False), "b3": (True, True), "b6": (False, False)},
        )

        # 4. Non-predecessor transition (e.g. skipped/multi-track box) is not marked continuous
        non_pred_entries = [
            {"index": 1, "played": 24, "context_frames": 0, "timeline": {"box": "b1"}},
            {"index": 4, "played": 24, "context_frames": 22, "timeline": {"box": "b4"}},
        ]
        npb = export_seams.boundaries_from_continuous_entries(
            non_pred_entries, timeline=tl, scene_start_indices={1, 4}
        )
        self.assertEqual(
            {b["box_id"]: (b["same_scene"], b["continuous"]) for b in npb},
            {"b4": (True, False)},
        )

        # 5. Legacy manifests without cut/new_scene and no timeline default to same_scene=True,
        #    continuous=bool(context_frames) instead of letting scene_start_indices force False.
        legacy_entries = [
            {"index": 1, "played": 24, "context_frames": 0, "timeline": {"box": "b1"}},
            {"index": 2, "played": 24, "context_frames": 0, "timeline": {"box": "b2"}},
            {"index": 3, "played": 24, "context_frames": 22, "timeline": {"box": "b3"}},
        ]
        lb = export_seams.boundaries_from_continuous_entries(legacy_entries, scene_start_indices={1, 2, 3})
        self.assertEqual(
            {b["box_id"]: (b["same_scene"], b["continuous"]) for b in lb},
            {"b2": (True, False), "b3": (True, True)},
        )

    def test_continuous_export_seams_verify_same_scene_cut_and_broken_chain_defects(self):
        def _moving_bar(x_pos, *, bar_w=12):
            arr = np.full((H, W, 3), 60, dtype=np.uint8)
            x0 = int(x_pos) % W
            for dx in range(bar_w):
                arr[:, (x0 + dx) % W, :] = 220
            return arr

        def _checkerboard(phase=0):
            yy, xx = np.indices((H, W))
            mask = (((yy // 8) + (xx // 8) + phase) % 2) == 0
            arr = np.where(mask[..., None], 230, 25).astype(np.uint8)
            return np.repeat(arr, 3, axis=2)

        sr = 24000
        fps = 24

        with tempfile.TemporaryDirectory() as tmp:
            # A. Same-scene cut (cut=True, new_scene=False) emits exposure_jump & chroma_shift,
            #    while genuine new-scene cut (cut=True, new_scene=True) suppresses them.
            neutral_dark = _solid(90, 90, 90)
            warm_bright = _solid(225, 165, 95)
            frames_cut = [neutral_dark] * 24 + [warm_bright] * 24 + [neutral_dark] * 24
            mp4_cut = os.path.join(tmp, "cut_seams.mp4")
            _write_test_mp4(mp4_cut, frames_cut, fps=fps, audio=_sine_wave(3 * sr, sr, freq=220.0, amp=0.15), sample_rate=sr)

            b1 = rules.Box(id="b1", frames=24, prompt="", cut=False, seed=1, first="", last="", new_scene=False)
            b2 = rules.Box(id="b2", frames=24, prompt="", cut=True, seed=2, first="", last="", new_scene=False)
            b3 = rules.Box(id="b3", frames=24, prompt="", cut=True, seed=3, first="", last="", new_scene=True)
            tl_cut = rules.Timeline(prompt="", boxes=[b1, b2, b3])
            entries_cut = [
                {"index": 1, "played": 24, "context_frames": 0, "timeline": {"box": "b1", "cut": False, "new_scene": False}},
                {"index": 2, "played": 24, "context_frames": 0, "timeline": {"box": "b2", "cut": True, "new_scene": False}},
                {"index": 3, "played": 24, "context_frames": 0, "timeline": {"box": "b3", "cut": True, "new_scene": True}},
            ]
            for timeline_arg in (tl_cut, None):
                built = export_seams.boundaries_from_continuous_entries(
                    entries_cut, timeline=timeline_arg, scene_start_indices={1, 2, 3}
                )
                res, meta = export_seams.verify_export_seams(mp4_cut, built, export_kind="continuous_latent")
                self.assertEqual(meta["status"], "ok")
                b2_kinds = {i["kind"] for i in res["b2"]["issues"]}
                self.assertIn("exposure_jump", b2_kinds)
                self.assertIn("chroma_shift", b2_kinds)
                self.assertNotIn("seam_freeze", b2_kinds)
                self.assertNotIn("speed_ratio", b2_kinds)
                self.assertNotIn("contrast_flash", b2_kinds)
                b3_video_kinds = {i["kind"] for i in res["b3"]["issues"] if i["category"] in ("video", "chroma")}
                self.assertEqual(b3_video_kinds, set())

            # B. Broken-chain continuation (seg 2 in scene_start_indices) runs freeze, speed, and flash checks.
            cont_entries = [
                {"index": 1, "played": 24, "context_frames": 0, "timeline": {"box": "b1", "cut": False, "new_scene": False}},
                {"index": 2, "played": 24, "context_frames": 22, "timeline": {"box": "b2", "cut": False, "new_scene": False}},
            ]
            cont_boundaries = export_seams.boundaries_from_continuous_entries(
                cont_entries, scene_start_indices={1, 2}
            )
            self.assertTrue(cont_boundaries[0]["same_scene"])
            self.assertTrue(cont_boundaries[0]["continuous"])

            # B1. Synthetic seam_freeze (moving bar repeats the boundary frame once)
            before_freeze = [_moving_bar(i * 3) for i in range(24)]
            after_freeze = [_moving_bar(23 * 3)] + [_moving_bar((24 + i) * 3) for i in range(23)]
            mp4_freeze = os.path.join(tmp, "cont_freeze.mp4")
            _write_test_mp4(mp4_freeze, before_freeze + after_freeze, fps=fps, audio=_sine_wave(2 * sr, sr, amp=0.15), sample_rate=sr)
            res_f, _ = export_seams.verify_export_seams(mp4_freeze, cont_boundaries, export_kind="continuous_latent")
            self.assertIn("seam_freeze", {i["kind"] for i in res_f["b2"]["issues"]})

            # B2. Synthetic speed_ratio (1 px/frame before seam -> 6 px/frame after seam)
            before_speed = [_moving_bar(i * 1) for i in range(24)]
            after_speed = [_moving_bar(24 + i * 6) for i in range(24)]
            mp4_speed = os.path.join(tmp, "cont_speed.mp4")
            _write_test_mp4(mp4_speed, before_speed + after_speed, fps=fps, audio=_sine_wave(2 * sr, sr, amp=0.15), sample_rate=sr)
            res_s, _ = export_seams.verify_export_seams(mp4_speed, cont_boundaries, export_kind="continuous_latent")
            self.assertIn("speed_ratio", {i["kind"] for i in res_s["b2"]["issues"]})

            # B3. Synthetic contrast_flash (high-contrast checkerboard drops to flat gray on after_frames[0])
            chk = _checkerboard(0)
            before_flash = [chk for _ in range(24)]
            after_flash = [_solid(128, 128, 128)] + [chk for _ in range(23)]
            mp4_flash = os.path.join(tmp, "cont_flash.mp4")
            _write_test_mp4(mp4_flash, before_flash + after_flash, fps=fps, audio=_sine_wave(2 * sr, sr, amp=0.15), sample_rate=sr)
            res_c, _ = export_seams.verify_export_seams(mp4_flash, cont_boundaries, export_kind="continuous_latent")
            self.assertIn("contrast_flash", {i["kind"] for i in res_c["b2"]["issues"]})


if __name__ == "__main__":
    unittest.main()
