"""Unit tests for h3_continuity/benchmark.py, tools/measure.py, and benchmark wiring in tools/smoke.py."""

import contextlib
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import av
import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from h3_continuity import benchmark, store, timing  # noqa: E402
import measure as measure_cli  # noqa: E402
import smoke  # noqa: E402


def _write_rgb_mp4(path: Path, frames: list[np.ndarray], fps: int = 24) -> None:
    """Write a list of uint8 RGB (H, W, 3) frames to an H.264 MP4 using PyAV."""
    h, w, _ = frames[0].shape
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("libx264", rate=fps)
        stream.width = w
        stream.height = h
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": "10", "preset": "ultrafast"}
        stream.codec_context.max_b_frames = 0
        for arr in frames:
            frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(arr), format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)


def _moving_color_frames(
    count: int,
    *,
    h: int = 64,
    w: int = 96,
    base_rgb: tuple[int, int, int] = (120, 120, 120),
    noise_sigma: float = 0.0,
    seed: int = 0,
    bar_offset: int = 0,
) -> list[np.ndarray]:
    """Generate synthetic moving-bar RGB uint8 frames with controlled color and grain."""
    rng = np.random.default_rng(seed)
    frames = []
    for i in range(count):
        img = np.zeros((h, w, 3), dtype=np.float64)
        img[..., 0] = base_rgb[0]
        img[..., 1] = base_rgb[1]
        img[..., 2] = base_rgb[2]
        x0 = (bar_offset + i * 2) % max(1, w - 12)
        img[:, x0:x0 + 10, :] = np.clip(np.array(base_rgb) + 60.0, 0, 255)
        if noise_sigma > 0.0:
            img += rng.normal(0.0, noise_sigma, (h, w, 3))
        frames.append(np.clip(img, 0, 255).astype(np.uint8))
    return frames


def _build_sequence_fixture(
    folder: Path,
    *,
    name: str = "test-seq",
    include_artifacts: bool = True,
    drift_step: int = 12,
    noise_step: float = 4.0,
    stale_overlap: bool = False,
    new_scene_third: bool = False,
) -> Path:
    """Create a 3-segment synthetic sequence folder with manifest, MP4s, and optional audio+latents."""
    folder.mkdir(parents=True, exist_ok=True)
    fps = 24
    sr = 8000
    context_frames = 22  # 17*1 + 5 -> 7 latent tokens
    ctx_tokens = timing.tokens_for_frames(context_frames)
    seg_tokens = 12

    segments = []
    prev_latent = None
    prev_wave = None

    # Create a distinctive chirp waveform so overlap_lag correlation is high and unambiguous.
    t_total = np.arange(timing.sample_at_frame(120, sr), dtype=np.float64) / sr
    full_signal = (0.3 * np.sin(2.0 * np.pi * (220.0 + 300.0 * t_total) * t_total)).astype(np.float32)

    for seg_i in range(3):
        idx = seg_i + 1
        st = store.stem(idx)
        vid_name = f"{st}.mp4"
        is_new_scene = bool(new_scene_third and seg_i == 2)
        ctx = 0 if (seg_i == 0 or is_new_scene) else context_frames
        played = 24

        base_r = max(10, min(240, 130 - seg_i * drift_step))
        base_g = max(10, min(240, 125 - seg_i * drift_step))
        base_b = max(10, min(240, 120 - seg_i * (drift_step // 2)))
        frames = _moving_color_frames(
            played,
            base_rgb=(base_r, base_g, base_b),
            noise_sigma=seg_i * noise_step,
            seed=10 + seg_i,
            bar_offset=seg_i * 10,
        )
        _write_rgb_mp4(folder / vid_name, frames, fps=fps)

        entry = {
            "index": idx,
            "stem": st,
            "frames": played + ctx,
            "played": played,
            "context_frames": ctx,
            "carried_audio": bool(ctx > 0),
            "audio_sample_rate": sr if include_artifacts else None,
            "video": {"file": vid_name, "fps": fps, "frames": played, "width": 96, "height": 64},
            "timeline": {"box": f"b{idx:03d}", "new_scene": is_new_scene},
        }
        segments.append(entry)

        if include_artifacts:
            torch.manual_seed(100 + seg_i)
            vid_lat = torch.randn(1, 8, seg_tokens, 4, 4, dtype=torch.float32) * 0.5
            if prev_latent is not None and ctx > 0 and not stale_overlap:
                vid_lat[:, :, :ctx_tokens] = prev_latent[:, :, -ctx_tokens:].clone()
            elif prev_latent is not None and ctx > 0 and stale_overlap:
                vid_lat[:, :, :ctx_tokens] = prev_latent[:, :, -ctx_tokens:].clone() + 0.5
            aud_lat = torch.zeros(1, 4, 2, 10, dtype=torch.float32)

            total_samples = timing.sample_at_frame(played + ctx, sr)
            overlap_samples = timing.sample_at_frame(ctx, sr)
            start_off = seg_i * timing.sample_at_frame(played, sr)
            if prev_wave is not None and ctx > 0:
                ref_tail = prev_wave[:, -overlap_samples:]
                new_part = torch.from_numpy(full_signal[start_off:start_off + (total_samples - overlap_samples)]).unsqueeze(0)
                wave = torch.cat([ref_tail, new_part], dim=-1)
            else:
                wave = torch.from_numpy(full_signal[start_off:start_off + total_samples]).unsqueeze(0)

            store.save_segment(str(folder), entry, vid_lat, aud_lat, wave)
            prev_latent = vid_lat
            prev_wave = wave

    manifest = {"version": 1, "name": name, "segments": segments, "takes": []}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return folder


class BenchmarkEvaluatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h3c-bench-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_evaluates_all_15_diagnostics_color_metrics_and_slopes_read_only(self):
        seq_dir = _build_sequence_fixture(self.tmp / "seq_full", include_artifacts=True, drift_step=18, noise_step=5.0)
        manifest_before = hashlib.sha256((seq_dir / "manifest.json").read_bytes()).hexdigest()

        report = benchmark.evaluate_sequence(seq_dir, every=4)
        manifest_after = hashlib.sha256((seq_dir / "manifest.json").read_bytes()).hexdigest()
        self.assertEqual(manifest_before, manifest_after, "evaluate_sequence must be strictly read-only")

        self.assertEqual(report["summary"]["segment_count"], 3)
        segs = report["segments"]
        self.assertEqual(len(segs), 3)

        # Segment 1 is the scene anchor.
        s1 = segs[0]
        self.assertEqual(s1["segment"], 1)
        self.assertEqual(s1["anchor_segment"], 1)
        self.assertEqual(s1["delta_e76"], 0.0)
        self.assertIn("L", s1["lab"])
        self.assertIn("a", s1["lab"])
        self.assertIn("b", s1["lab"])
        self.assertEqual(len(s1["texture"]), 3)
        self.assertEqual(s1["texture_ratio"], [1.0, 1.0, 1.0])
        self.assertEqual(s1["seam"]["video_join"]["status"], "unavailable")

        # Segments 2 and 3 execute all 10 check_frames + 5 seam_checks diagnostics.
        for seg in segs[1:]:
            self.assertGreater(seg["delta_e76"], 0.0)
            self.assertGreaterEqual(seg["saturation"], 0.0)
            self.assertLessEqual(seg["saturation"], 1.0)
            self.assertGreaterEqual(seg["crush16"], 0.0)
            self.assertLessEqual(seg["crush16"], 1.0)
            self.assertIsInstance(seg["vignette"], float)
            self.assertIsInstance(seg["crackle"], float)
            self.assertIsInstance(seg["words"], str)
            self.assertIsInstance(seg["holds"], list)

            seam = seg["seam"]
            self.assertIsInstance(seam["vignette_step"], float)
            self.assertIsInstance(seam["adjacent_luma_step"], float)
            self.assertIsInstance(seam["adjacent_chroma_step"], dict)
            self.assertIn("delta_ab", seam["adjacent_chroma_step"])
            self.assertIn("wb_shift", seam["adjacent_chroma_step"])
            self.assertIn("frozen", seam["seam_freeze"])
            self.assertIn("ratio", seam["motion_speed_ratio"])
            self.assertEqual(seam["video_join"]["status"], "ok")
            self.assertEqual(seam["audio_join"]["status"], "ok")
            self.assertEqual(seam["overlap_lag"]["status"], "ok")
            self.assertEqual(seam["overlap_lag"]["delay_samples"], 0)
            self.assertEqual(seam["phase_drift"]["status"], "ok")
            self.assertEqual(len(seam["phase_drift"]["pairs"]), 5)
            self.assertEqual(seam["latent_overlap_mismatch"]["status"], "ok")
            self.assertFalse(seam["latent_overlap_mismatch"]["stale"])
            self.assertAlmostEqual(seam["latent_overlap_mismatch"]["overlap_mad"], 0.0, places=5)

        # Full seam diagnostics are aggregated into summary.
        summary = report["summary"]
        for key in (
            "max_chroma_step",
            "max_wb_shift",
            "max_abs_vignette_step",
            "max_audio_rms_step_db",
            "max_audio_sample_jump",
            "max_audio_overlap_lag_ms",
            "min_audio_overlap_correlation",
            "max_phase_mean_delta",
            "max_phase_spread_delta",
            "max_motion_speed_ratio",
            "min_motion_speed_ratio",
        ):
            self.assertIsNotNone(summary[key], f"Expected {key} to be populated in summary")
        self.assertIsInstance(summary["seam_chroma_flag_count"], int)
        self.assertIsInstance(summary["motion_speed_flag_count"], int)
        self.assertIsNone(s1["seam"]["adjacent_chroma_step"])

        # Drift slopes reflect darkening (negative L* slope) and growing ΔE76 / crackle.
        slopes = report["slopes"]
        self.assertGreater(slopes["delta_e76"], 0.0)
        self.assertLess(slopes["lightness"], 0.0)
        self.assertIsNotNone(slopes["texture"])
        self.assertGreater(slopes["crackle"], 0.0)

    def test_absent_audio_and_latents_report_explicit_unavailable(self):
        seq_dir = _build_sequence_fixture(self.tmp / "seq_video_only", include_artifacts=False)
        report = benchmark.evaluate_sequence(seq_dir, every=4)
        s2_seam = report["segments"][1]["seam"]
        self.assertEqual(s2_seam["video_join"]["status"], "ok")
        self.assertEqual(s2_seam["audio_join"]["status"], "unavailable")
        self.assertEqual(s2_seam["overlap_lag"]["status"], "unavailable")
        self.assertEqual(s2_seam["phase_drift"]["status"], "unavailable")
        self.assertEqual(s2_seam["latent_overlap_mismatch"]["status"], "unavailable")
        self.assertIsNone(report["summary"]["stale_overlap_count"])
        g_stale_closed = benchmark.evaluate_gates(report, {"max_stale_overlaps": 0})
        self.assertFalse(g_stale_closed["passed"])
        self.assertEqual(len(g_stale_closed["failures"]), 1)
        g_stale_allowed = benchmark.evaluate_gates(report, {"max_stale_overlaps": 0}, allow_missing=True)
        self.assertTrue(g_stale_allowed["passed"])
        self.assertTrue(g_stale_allowed["checks"][0].get("skipped"))

    def test_stale_latent_overlap_and_new_scene_anchor_reset(self):
        seq_dir = _build_sequence_fixture(
            self.tmp / "seq_stale",
            include_artifacts=True,
            stale_overlap=True,
            new_scene_third=True,
        )
        report = benchmark.evaluate_sequence(seq_dir, every=4)
        self.assertEqual(report["summary"]["segment_count"], 3)
        self.assertEqual(report["summary"]["evaluated_seam_count"], 1)
        self.assertTrue(report["segments"][1]["joined"])
        self.assertFalse(report["segments"][1]["new_scene"])
        self.assertTrue(report["segments"][1]["seam"]["latent_overlap_mismatch"]["stale"])
        self.assertEqual(report["summary"]["stale_overlap_count"], 1)

        # Segment 3 started a new scene: anchor resets, ΔE76 resets to 0, and cross-scene seams are skipped.
        s3 = report["segments"][2]
        self.assertEqual(s3["anchor_segment"], 3)
        self.assertEqual(s3["delta_e76"], 0.0)
        self.assertTrue(s3["new_scene"])
        self.assertFalse(s3["joined"])
        s3_seam = s3["seam"]
        for scalar_key in (
            "vignette_step",
            "adjacent_luma_step",
            "adjacent_chroma_step",
            "seam_freeze",
            "motion_speed_ratio",
        ):
            self.assertIsNone(s3_seam[scalar_key], f"Expected {scalar_key} to be None on new_scene cut")
        for check_key in (
            "video_join",
            "audio_join",
            "overlap_lag",
            "phase_drift",
            "latent_overlap_mismatch",
        ):
            self.assertEqual(s3_seam[check_key]["status"], "unavailable")
            self.assertIn("new scene", s3_seam[check_key]["reason"].lower())

        # Per-scene partition exposes 2 scenes; single-segment Scene 2 has None slopes so top-level slopes match Scene 1.
        self.assertEqual(len(report["scenes"]), 2)
        self.assertEqual(report["scenes"][0]["segments"], [1, 2])
        self.assertEqual(report["scenes"][1]["segments"], [3])
        self.assertTrue(all(v is None for v in report["scenes"][1]["slopes"].values()))
        self.assertEqual(report["slopes"], report["scenes"][0]["slopes"])

    def test_multi_scene_cut_gates_seams_aggregates_per_scene_slopes_and_passes_tight_gates(self):
        folder = self.tmp / "seq_multi_scene"
        folder.mkdir(parents=True, exist_ok=True)
        fps = 24
        sr = 8000
        context_frames = 22
        ctx_tokens = timing.tokens_for_frames(context_frames)
        seg_tokens = 12
        played = 24

        # 5 segments across 2 unequal-length scenes (3 vs 2) so weighted != unweighted slope mean:
        # Scene 1 (segs 1-3): dark neutral (104,104,104) -> (96,96,96) -> (88,88,88), quiet audio (amp 0.05)
        # Scene 2 (segs 4-5): sharp new_scene cut to bright magenta (235,45,215) -> (233,45,213), loud audio (amp 0.8)
        specs = [
            {"rgb": (104, 104, 104), "new_scene": False, "ctx": 0, "amp": 0.05, "noise": 0.0},
            {"rgb": (96, 96, 96), "new_scene": False, "ctx": context_frames, "amp": 0.05, "noise": 0.5},
            {"rgb": (88, 88, 88), "new_scene": False, "ctx": context_frames, "amp": 0.05, "noise": 0.5},
            {"rgb": (235, 45, 215), "new_scene": True, "ctx": 0, "amp": 0.80, "noise": 0.0},
            {"rgb": (233, 45, 213), "new_scene": False, "ctx": context_frames, "amp": 0.80, "noise": 0.5},
        ]

        t_total = np.arange(timing.sample_at_frame(200, sr), dtype=np.float64) / sr
        base_chirp = np.sin(2.0 * np.pi * (220.0 + 250.0 * t_total) * t_total).astype(np.float32)

        segments = []
        prev_latent = None
        prev_wave = None
        for seg_i, spec in enumerate(specs):
            idx = seg_i + 1
            st = store.stem(idx)
            vid_name = f"{st}.mp4"
            ctx = spec["ctx"]
            frames = _moving_color_frames(
                played,
                base_rgb=spec["rgb"],
                noise_sigma=spec["noise"],
                seed=20 + seg_i,
                bar_offset=seg_i * 48,
            )
            _write_rgb_mp4(folder / vid_name, frames, fps=fps)

            entry = {
                "index": idx,
                "stem": st,
                "frames": played + ctx,
                "played": played,
                "context_frames": ctx,
                "carried_audio": bool(ctx > 0),
                "audio_sample_rate": sr,
                "video": {"file": vid_name, "fps": fps, "frames": played, "width": 96, "height": 64},
                "timeline": {"box": f"b{idx:03d}", "new_scene": spec["new_scene"]},
            }
            segments.append(entry)

            torch.manual_seed(200 + seg_i)
            vid_lat = torch.randn(1, 8, seg_tokens, 4, 4, dtype=torch.float32) * 0.5
            if prev_latent is not None and ctx > 0:
                vid_lat[:, :, :ctx_tokens] = prev_latent[:, :, -ctx_tokens:].clone()
            aud_lat = torch.zeros(1, 4, 2, 10, dtype=torch.float32)

            total_samples = timing.sample_at_frame(played + ctx, sr)
            overlap_samples = timing.sample_at_frame(ctx, sr)
            start_off = seg_i * timing.sample_at_frame(played, sr)
            if prev_wave is not None and ctx > 0:
                ref_tail = prev_wave[:, -overlap_samples:]
                new_part = torch.from_numpy(
                    spec["amp"] * base_chirp[start_off:start_off + (total_samples - overlap_samples)]
                ).unsqueeze(0)
                wave = torch.cat([ref_tail, new_part], dim=-1)
            else:
                wave = torch.from_numpy(
                    spec["amp"] * base_chirp[start_off:start_off + total_samples]
                ).unsqueeze(0)

            store.save_segment(str(folder), entry, vid_lat, aud_lat, wave)
            prev_latent = vid_lat
            prev_wave = wave

        manifest = {"version": 1, "name": "multi-scene", "segments": segments, "takes": []}
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        report = benchmark.evaluate_sequence(folder, every=4)
        segs = report["segments"]
        self.assertEqual([s["new_scene"] for s in segs], [False, False, False, True, False])
        self.assertEqual([s["joined"] for s in segs], [False, True, True, False, True])

        # Segment 4 (new_scene cut) has unavailable seam payloads and None scalar seam steps.
        s4_seam = segs[3]["seam"]
        for scalar_key in (
            "vignette_step",
            "adjacent_luma_step",
            "adjacent_chroma_step",
            "seam_freeze",
            "motion_speed_ratio",
        ):
            self.assertIsNone(s4_seam[scalar_key])
        for check_key in (
            "video_join",
            "audio_join",
            "overlap_lag",
            "phase_drift",
            "latent_overlap_mismatch",
        ):
            self.assertEqual(s4_seam[check_key]["status"], "unavailable")
            self.assertIn("new scene", s4_seam[check_key]["reason"].lower())

        # Summary seam maxima and flag counts reflect ONLY joined within-scene seams (segs 2, 3, & 5).
        summary = report["summary"]
        self.assertEqual(summary["segment_count"], 5)
        self.assertEqual(summary["evaluated_seam_count"], 3)
        self.assertEqual(summary["seam_flash_count"], 0)
        self.assertEqual(summary["seam_freeze_count"], 0)
        self.assertEqual(summary["seam_chroma_flag_count"], 0)
        self.assertEqual(summary["motion_speed_flag_count"], 0)
        self.assertLess(summary["max_abs_luma_step"], 5.0)
        self.assertLess(summary["max_chroma_step"], 5.0)
        self.assertLess(summary["max_wb_shift"], 0.1)
        self.assertLess(summary["max_audio_rms_step_db"], 3.0)

        # Per-scene summaries & segment-weighted slopes reflect within-scene darkening (negative L* slope)
        # with 3:2 weighting (distinct from the unweighted mean) instead of being inverted by the scene-4 jump.
        self.assertEqual(len(report["scenes"]), 2)
        sc1, sc2 = report["scenes"]
        self.assertEqual(sc1["anchor_segment"], 1)
        self.assertEqual(sc1["segments"], [1, 2, 3])
        self.assertEqual(sc1["segment_count"], 3)
        self.assertEqual(sc1["summary"]["evaluated_seam_count"], 2)
        self.assertEqual(sc2["anchor_segment"], 4)
        self.assertEqual(sc2["segments"], [4, 5])
        self.assertEqual(sc2["segment_count"], 2)
        self.assertEqual(sc2["summary"]["evaluated_seam_count"], 1)
        self.assertLess(sc1["slopes"]["lightness"], 0.0)
        self.assertLess(sc2["slopes"]["lightness"], 0.0)
        expected_weighted_luma = round((3 * sc1["slopes"]["lightness"] + 2 * sc2["slopes"]["lightness"]) / 5.0, 6)
        unweighted_luma = round((sc1["slopes"]["lightness"] + sc2["slopes"]["lightness"]) / 2.0, 6)
        self.assertNotAlmostEqual(expected_weighted_luma, unweighted_luma, places=2)
        self.assertAlmostEqual(report["slopes"]["lightness"], expected_weighted_luma, places=5)
        self.assertLess(report["slopes"]["lightness"], 0.0)

        # Tight seam gates pass because cross-scene jumps were gated out.
        gate_res = benchmark.evaluate_gates(
            report,
            {
                "max_seam_luma_step": 5.0,
                "max_chroma_step": 5.0,
                "max_wb_shift": 0.1,
                "max_audio_rms_step_db": 3.0,
                "max_seam_flashes": 0,
                "max_seam_freezes": 0,
                "max_seam_chroma_flags": 0,
                "max_motion_speed_flags": 0,
            },
        )
        self.assertTrue(gate_res["passed"], gate_res["failures"])

        # Markdown report clearly labels the new_scene cut row.
        md = benchmark.format_markdown(report)
        self.assertIn("| Evaluated Seams | 3 |", md)
        self.assertIn("| 4 (new scene) |", md)
        self.assertIn("| scene cut | scene cut |", md)

    def test_opening_segment_new_scene_true_not_formatted_as_scene_cut(self):
        folder = self.tmp / "seq_opening_new_scene"
        folder.mkdir(parents=True, exist_ok=True)
        specs = [
            {"rgb": (110, 110, 110), "new_scene": True, "ctx": 0},
            {"rgb": (108, 108, 108), "new_scene": False, "ctx": 22},
            {"rgb": (220, 60, 180), "new_scene": True, "ctx": 0},
        ]
        segments = []
        for idx, spec in enumerate(specs, start=1):
            st = store.stem(idx)
            vid_name = f"{st}.mp4"
            _write_rgb_mp4(folder / vid_name, _moving_color_frames(24, base_rgb=spec["rgb"], seed=50 + idx), fps=24)
            segments.append({
                "index": idx,
                "stem": st,
                "frames": 24 + spec["ctx"],
                "played": 24,
                "context_frames": spec["ctx"],
                "carried_audio": False,
                "audio_sample_rate": None,
                "video": {"file": vid_name, "fps": 24, "frames": 24, "width": 96, "height": 64},
                "timeline": {"box": f"b{idx:03d}", "new_scene": spec["new_scene"]},
            })
        (folder / "manifest.json").write_text(
            json.dumps({"version": 1, "name": "opening-new-scene", "segments": segments, "takes": []}, indent=2),
            encoding="utf-8",
        )

        report = benchmark.evaluate_sequence(folder, every=4)
        self.assertTrue(report["segments"][0]["new_scene"])
        self.assertFalse(report["segments"][0]["joined"])
        self.assertEqual(
            report["segments"][0]["seam"]["video_join"]["reason"],
            "First segment has no predecessor.",
        )

        md = benchmark.format_markdown(report)
        row1 = next(line for line in md.splitlines() if line.startswith("| 1 "))
        row3 = next(line for line in md.splitlines() if line.startswith("| 3 "))
        self.assertNotIn("(new scene)", row1)
        self.assertNotIn("scene cut", row1)
        self.assertIn("| unavailable | unavailable |", row1)
        self.assertIn("| 3 (new scene) |", row3)
        self.assertIn("| scene cut | scene cut |", row3)

    def test_all_cut_and_unjoined_hard_cut_sequences_skip_seams_and_fail_closed_in_gates(self):
        # All-cut sequence: every segment after segment 1 is a new_scene with context_frames=0.
        all_cut_dir = self.tmp / "seq_all_cuts"
        all_cut_dir.mkdir(parents=True, exist_ok=True)
        colors = [(40, 40, 40), (220, 30, 30), (30, 220, 220)]
        segments = []
        for idx, rgb in enumerate(colors, start=1):
            st = store.stem(idx)
            vid_name = f"{st}.mp4"
            _write_rgb_mp4(all_cut_dir / vid_name, _moving_color_frames(24, base_rgb=rgb, seed=idx), fps=24)
            segments.append({
                "index": idx,
                "stem": st,
                "frames": 24,
                "played": 24,
                "context_frames": 0,
                "carried_audio": False,
                "audio_sample_rate": None,
                "video": {"file": vid_name, "fps": 24, "frames": 24, "width": 96, "height": 64},
                "timeline": {"box": f"b{idx:03d}", "new_scene": idx > 1},
            })
        (all_cut_dir / "manifest.json").write_text(
            json.dumps({"version": 1, "name": "all-cuts", "segments": segments, "takes": []}, indent=2),
            encoding="utf-8",
        )

        report = benchmark.evaluate_sequence(all_cut_dir, every=4)
        summary = report["summary"]
        self.assertEqual(summary["segment_count"], 3)
        self.assertEqual(summary["evaluated_seam_count"], 0)
        self.assertEqual(len(report["scenes"]), 3)
        self.assertTrue(all(v is None for v in report["slopes"].values()))
        for max_key in (
            "max_boundary_frame_mae",
            "max_abs_luma_step",
            "max_overlap_mad",
            "max_chroma_step",
            "max_wb_shift",
            "max_abs_vignette_step",
            "max_audio_rms_step_db",
            "max_audio_sample_jump",
            "max_audio_overlap_lag_ms",
            "min_audio_overlap_correlation",
            "max_phase_mean_delta",
            "max_phase_spread_delta",
            "max_motion_speed_ratio",
            "min_motion_speed_ratio",
        ):
            self.assertIsNone(summary[max_key], f"Expected {max_key} to be None on all-cut sequence")
        for count_key in (
            "seam_freeze_count",
            "seam_flash_count",
            "stale_overlap_count",
            "seam_chroma_flag_count",
            "motion_speed_flag_count",
            "post_guide_reset_count",
            "localized_pop_count",
        ):
            self.assertIsNone(summary[count_key], f"Expected {count_key} to be None on all-cut sequence")

        # Fail-closed when allow_missing=False, skipped when allow_missing=True (both continuous and count gates).
        all_count_gates = {
            "max_seam_freezes": 0,
            "max_seam_flashes": 0,
            "max_stale_overlaps": 0,
            "max_seam_chroma_flags": 0,
            "max_motion_speed_flags": 0,
            "max_post_guide_resets": 0,
            "max_localized_pops": 0,
        }
        res_closed = benchmark.evaluate_gates(
            report,
            {"max_boundary_frame_mae": 10.0, "max_seam_luma_step": 5.0, **all_count_gates},
            allow_missing=False,
        )
        self.assertFalse(res_closed["passed"])
        self.assertEqual(len(res_closed["failures"]), 2 + len(all_count_gates))

        res_opt = benchmark.evaluate_gates(
            report,
            {"max_boundary_frame_mae": 10.0, "max_seam_luma_step": 5.0, **all_count_gates},
            allow_missing=True,
        )
        self.assertTrue(res_opt["passed"])
        self.assertTrue(all(c.get("skipped") for c in res_opt["checks"]))

        # Unjoined hard cut (context_frames=0, new_scene=False) also skips cross-cut seams.
        hard_cut_dir = self.tmp / "seq_hard_cut"
        hard_cut_dir.mkdir(parents=True, exist_ok=True)
        hc_segments = []
        for idx, rgb in enumerate([(60, 60, 60), (210, 210, 40)], start=1):
            st = store.stem(idx)
            vid_name = f"{st}.mp4"
            _write_rgb_mp4(hard_cut_dir / vid_name, _moving_color_frames(24, base_rgb=rgb, seed=30 + idx), fps=24)
            hc_segments.append({
                "index": idx,
                "stem": st,
                "frames": 24,
                "played": 24,
                "context_frames": 0,
                "carried_audio": False,
                "audio_sample_rate": None,
                "video": {"file": vid_name, "fps": 24, "frames": 24, "width": 96, "height": 64},
                "timeline": {"box": f"b{idx:03d}", "new_scene": False},
            })
        (hard_cut_dir / "manifest.json").write_text(
            json.dumps({"version": 1, "name": "hard-cut", "segments": hc_segments, "takes": []}, indent=2),
            encoding="utf-8",
        )
        hc_report = benchmark.evaluate_sequence(hard_cut_dir, every=4)
        self.assertFalse(hc_report["segments"][1]["new_scene"])
        self.assertFalse(hc_report["segments"][1]["joined"])
        self.assertEqual(hc_report["segments"][1]["seam"]["video_join"]["status"], "unavailable")
        self.assertIn("context_frames=0", hc_report["segments"][1]["seam"]["video_join"]["reason"])
        self.assertIsNone(hc_report["segments"][1]["seam"]["adjacent_luma_step"])
        self.assertEqual(hc_report["summary"]["evaluated_seam_count"], 0)
        hc_md = benchmark.format_markdown(hc_report)
        self.assertIn("| 2 (cut) |", hc_md)
        self.assertIn("| cut | cut |", hc_md)

    def test_compare_reports_and_markdown_include_full_seam_and_plugin_deltas(self):
        base_dir = _build_sequence_fixture(self.tmp / "cmp_base", name="cmp_base", include_artifacts=True, drift_step=18)
        cand_dir = _build_sequence_fixture(self.tmp / "cmp_cand", name="cmp_cand", include_artifacts=True, drift_step=4)

        def score_plugin(anchor_frames, seg_frames, _ctx):
            return {"status": "ok", "score": round(float(np.mean(seg_frames)) / max(float(np.mean(anchor_frames)), 1.0), 4)}

        base_rep = benchmark.evaluate_sequence(base_dir, every=8, plugins={"luma_sim": score_plugin})
        cand_rep = benchmark.evaluate_sequence(cand_dir, every=8, plugins={"luma_sim": score_plugin})
        diff = benchmark.compare_reports(base_rep, cand_rep)

        for key in (
            "max_chroma_step",
            "max_wb_shift",
            "max_audio_rms_step_db",
            "max_audio_sample_jump",
            "max_audio_overlap_lag_ms",
            "min_audio_overlap_correlation",
            "max_phase_mean_delta",
            "max_phase_spread_delta",
            "max_motion_speed_ratio",
            "min_motion_speed_ratio",
        ):
            self.assertIn(key, diff["summary_deltas"])
            self.assertIsNotNone(diff["summary_deltas"][key])
        self.assertIn("luma_sim", diff["plugin_deltas"])
        self.assertIsNotNone(diff["plugin_deltas"]["luma_sim"])

        md = benchmark.format_markdown(cand_rep, comparison=diff)
        self.assertIn("Max Chroma Step", md)
        self.assertIn("Max Audio", md)
        self.assertIn("Max Phase Drift", md)
        self.assertIn("Plugin `luma_sim`", md)

        arms_md = benchmark.format_arms_markdown({"base": base_rep, "cand": cand_rep}, scenario="s1", baseline="base")
        self.assertIn("Plugin Deltas vs `base`", arms_md)
        self.assertIn("`luma_sim`", arms_md)

    def _save_audio_seam_pair(
        self,
        folder: Path,
        *,
        prev_entry: dict,
        curr_entry: dict,
        prev_wave: np.ndarray,
        curr_wave: np.ndarray,
    ) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        vid_lat = torch.zeros(1, 8, 2, 4, 4, dtype=torch.float32)
        aud_lat = torch.zeros(1, 4, 2, 10, dtype=torch.float32)
        store.save_segment(
            str(folder),
            prev_entry,
            vid_lat,
            aud_lat,
            torch.from_numpy(np.asarray(prev_wave, dtype=np.float32)),
        )
        store.save_segment(
            str(folder),
            curr_entry,
            vid_lat,
            aud_lat,
            torch.from_numpy(np.asarray(curr_wave, dtype=np.float32)),
        )

    def test_audio_seam_bounds_grid_padded_predecessor_to_played_frames(self):
        """A grid-padded predecessor (frames=107, played=90) must be measured at frame 90 for both audio_join and overlap_lag."""
        folder = self.tmp / "audio_seam_grid_padded"
        sr = 8000
        prev_frames = 107
        prev_played = 90
        curr_ctx = 22
        curr_played = 24
        curr_frames = curr_ctx + curr_played

        # Predecessor: loud (amp 0.8) swept chirp across played frames [0, 90),
        # quiet (amp 0.1) unrelated tone in unplayed tail [90, 107).
        prev_total = timing.sample_at_frame(prev_frames, sr)
        prev_played_end = timing.sample_at_frame(prev_played, sr)
        t_prev = np.arange(prev_total, dtype=np.float64) / sr
        chirp = 0.8 * np.sin(2.0 * np.pi * (180.0 * t_prev + 240.0 * t_prev * t_prev))
        unplayed_tail = 0.1 * np.sin(2.0 * np.pi * 220.0 * t_prev)
        prev_wave = np.where(np.arange(prev_total) < prev_played_end, chirp, unplayed_tail)[None, :]

        # Successor carries frames [68, 90) from predecessor's played tail, followed by quiet (amp 0.1) audio.
        # Without played-frame capping, audio_join would read the quiet unplayed tail (~0 dB) and
        # overlap_lag would compare against [85, 107) instead of [68, 90) and fail correlation.
        overlap_samples = timing.sample_at_frame(curr_ctx, sr)
        curr_total = timing.sample_at_frame(curr_frames, sr)
        t_after = np.arange(curr_total - overlap_samples, dtype=np.float64) / sr
        carried = prev_wave[:, prev_played_end - overlap_samples : prev_played_end]
        after = (0.1 * np.sin(2.0 * np.pi * 220.0 * t_after))[None, :]
        curr_wave = np.concatenate([carried, after], axis=-1)

        prev_entry = {
            "index": 1,
            "stem": store.stem(1),
            "frames": prev_frames,
            "played": prev_played,
            "context_frames": 0,
            "carried_audio": False,
            "audio_sample_rate": sr,
        }
        curr_entry = {
            "index": 2,
            "stem": store.stem(2),
            "frames": curr_frames,
            "played": curr_played,
            "context_frames": curr_ctx,
            "carried_audio": True,
            "audio_sample_rate": sr,
        }
        self._save_audio_seam_pair(
            folder,
            prev_entry=prev_entry,
            curr_entry=curr_entry,
            prev_wave=prev_wave,
            curr_wave=curr_wave,
        )

        aj, ol = benchmark._evaluate_audio_seams(str(folder), prev_entry, curr_entry)
        self.assertEqual(aj["status"], "ok")
        self.assertAlmostEqual(aj["rms_step_db"], 20.0 * math.log10(0.1 / 0.8), delta=0.25)
        self.assertEqual(ol["status"], "ok")
        self.assertEqual(ol["delay_samples"], 0)
        self.assertEqual(ol["delay_ms"], 0.0)
        self.assertGreater(ol["correlation"], 0.99)

    def test_audio_seam_overlap_lag_preserves_full_overlap_when_prev_played_shorter_than_ctx(self):
        """When prev_played < curr_ctx, overlap_lag still slices full overlap_samples ending at prev_play_end."""
        folder = self.tmp / "audio_seam_short_prev_played"
        sr = 8000
        prev_ctx = 22
        prev_played = 10  # shorter than curr_ctx=22; played window is [22, 32), overlap is [10, 32)
        prev_frames = 46
        curr_ctx = 22
        curr_played = 24
        curr_frames = curr_ctx + curr_played

        prev_total = timing.sample_at_frame(prev_frames, sr)
        prev_play_end = timing.sample_at_frame(prev_ctx + prev_played, sr)
        t_prev = np.arange(prev_total, dtype=np.float64) / sr
        prev_wave = (0.5 * np.sin(2.0 * np.pi * (160.0 * t_prev + 300.0 * t_prev * t_prev)))[None, :]

        overlap_samples = timing.sample_at_frame(curr_ctx, sr)
        curr_total = timing.sample_at_frame(curr_frames, sr)
        t_after = np.arange(curr_total - overlap_samples, dtype=np.float64) / sr
        carried = prev_wave[:, prev_play_end - overlap_samples : prev_play_end]
        after = (0.5 * np.sin(2.0 * np.pi * 220.0 * t_after))[None, :]
        curr_wave = np.concatenate([carried, after], axis=-1)

        prev_entry = {
            "index": 1,
            "stem": store.stem(1),
            "frames": prev_frames,
            "played": prev_played,
            "context_frames": prev_ctx,
            "carried_audio": True,
            "audio_sample_rate": sr,
        }
        curr_entry = {
            "index": 2,
            "stem": store.stem(2),
            "frames": curr_frames,
            "played": curr_played,
            "context_frames": curr_ctx,
            "carried_audio": True,
            "audio_sample_rate": sr,
        }
        self._save_audio_seam_pair(
            folder,
            prev_entry=prev_entry,
            curr_entry=curr_entry,
            prev_wave=prev_wave,
            curr_wave=curr_wave,
        )

        aj, ol = benchmark._evaluate_audio_seams(str(folder), prev_entry, curr_entry)
        self.assertEqual(aj["status"], "partial")
        self.assertEqual(ol["status"], "ok")
        self.assertEqual(ol["delay_samples"], 0)
        self.assertGreater(ol["correlation"], 0.99)

    def test_audio_seam_stereo_waveform_bounds_played_and_overlap(self):
        """Stereo (2, S) waveforms are sliced consistently across both audio_join and overlap_lag."""
        folder = self.tmp / "audio_seam_stereo"
        sr = 8000
        prev_frames = 107
        prev_played = 90
        curr_ctx = 22
        curr_played = 24
        curr_frames = curr_ctx + curr_played

        prev_total = timing.sample_at_frame(prev_frames, sr)
        prev_played_end = timing.sample_at_frame(prev_played, sr)
        t_prev = np.arange(prev_total, dtype=np.float64) / sr
        left = np.where(
            np.arange(prev_total) < prev_played_end,
            0.8 * np.sin(2.0 * np.pi * (180.0 * t_prev + 220.0 * t_prev * t_prev)),
            0.1 * np.sin(2.0 * np.pi * 220.0 * t_prev),
        )
        right = np.where(
            np.arange(prev_total) < prev_played_end,
            0.8 * np.sin(2.0 * np.pi * (240.0 * t_prev + 190.0 * t_prev * t_prev)),
            0.1 * np.sin(2.0 * np.pi * 330.0 * t_prev),
        )
        prev_wave = np.stack([left, right], axis=0)

        overlap_samples = timing.sample_at_frame(curr_ctx, sr)
        curr_total = timing.sample_at_frame(curr_frames, sr)
        t_after = np.arange(curr_total - overlap_samples, dtype=np.float64) / sr
        carried = prev_wave[:, prev_played_end - overlap_samples : prev_played_end]
        after = np.stack(
            [
                0.2 * np.sin(2.0 * np.pi * 220.0 * t_after),
                0.2 * np.sin(2.0 * np.pi * 330.0 * t_after),
            ],
            axis=0,
        )
        curr_wave = np.concatenate([carried, after], axis=-1)

        prev_entry = {
            "index": 1,
            "stem": store.stem(1),
            "frames": prev_frames,
            "played": prev_played,
            "context_frames": 0,
            "carried_audio": False,
            "audio_sample_rate": sr,
        }
        curr_entry = {
            "index": 2,
            "stem": store.stem(2),
            "frames": curr_frames,
            "played": curr_played,
            "context_frames": curr_ctx,
            "carried_audio": True,
            "audio_sample_rate": sr,
        }
        self._save_audio_seam_pair(
            folder,
            prev_entry=prev_entry,
            curr_entry=curr_entry,
            prev_wave=prev_wave,
            curr_wave=curr_wave,
        )

        aj, ol = benchmark._evaluate_audio_seams(str(folder), prev_entry, curr_entry)
        self.assertEqual(aj["status"], "ok")
        self.assertAlmostEqual(aj["rms_step_db"], 20.0 * math.log10(0.2 / 0.8), delta=0.25)
        self.assertEqual(ol["status"], "ok")
        self.assertEqual(ol["delay_samples"], 0)
        self.assertGreater(ol["correlation"], 0.99)

    def test_audio_seam_short_trimmed_successor_returns_partial(self):
        """A trimmed successor with fewer than 12 played frames (<500 ms at 24 fps) must report status='partial'."""
        folder = self.tmp / "audio_seam_short_successor"
        sr = 8000
        prev_frames = 46
        curr_ctx = 22
        curr_played = 6  # 250 ms at 24 fps -> 2000 samples (< 4000-sample 500 ms window)
        curr_frames = 46

        t_prev = np.arange(timing.sample_at_frame(prev_frames, sr), dtype=np.float64) / sr
        prev_wave = (0.4 * np.sin(2.0 * np.pi * 220.0 * t_prev))[None, :]
        t_curr = np.arange(timing.sample_at_frame(curr_frames, sr), dtype=np.float64) / sr
        curr_wave = (0.4 * np.sin(2.0 * np.pi * 220.0 * t_curr))[None, :]

        prev_entry = {
            "index": 1,
            "stem": store.stem(1),
            "frames": prev_frames,
            "played": prev_frames,
            "context_frames": 0,
            "carried_audio": False,
            "audio_sample_rate": sr,
        }
        curr_entry = {
            "index": 2,
            "stem": store.stem(2),
            "frames": curr_frames,
            "played": curr_played,
            "context_frames": curr_ctx,
            "carried_audio": True,
            "audio_sample_rate": sr,
        }
        self._save_audio_seam_pair(
            folder,
            prev_entry=prev_entry,
            curr_entry=curr_entry,
            prev_wave=prev_wave,
            curr_wave=curr_wave,
        )

        aj, _ol = benchmark._evaluate_audio_seams(str(folder), prev_entry, curr_entry)
        self.assertEqual(aj["status"], "partial")
        expected_after = timing.sample_at_frame(curr_ctx + curr_played, sr) - timing.sample_at_frame(curr_ctx, sr)
        self.assertEqual(aj["after_samples"], expected_after)
        self.assertLess(aj["after_samples"], round(sr * 0.5))

    def test_audio_seam_empty_played_slice_returns_unavailable(self):
        """Out-of-bounds context_frames, played<=0, frames<=context_frames, or empty waveforms return unavailable."""
        sr = 8000
        t = np.arange(timing.sample_at_frame(46, sr), dtype=np.float64) / sr
        wave = (0.3 * np.sin(2.0 * np.pi * (180.0 * t + 260.0 * t * t)))[None, :]
        empty_wave = np.zeros((1, 0), dtype=np.float32)

        cases = [
            (
                "oob_prev_ctx",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 24, "context_frames": 60, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": 24, "context_frames": 22, "audio_sample_rate": sr},
                wave,
                wave,
                True,
            ),
            (
                "oob_curr_ctx",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 46, "context_frames": 0, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": 24, "context_frames": 60, "audio_sample_rate": sr},
                wave,
                wave,
                False,
            ),
            (
                "prev_played_zero",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 0, "context_frames": 0, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": 24, "context_frames": 22, "audio_sample_rate": sr},
                wave,
                wave,
                True,
            ),
            (
                "curr_played_zero",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 46, "context_frames": 0, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": 0, "context_frames": 22, "audio_sample_rate": sr},
                wave,
                wave,
                False,
            ),
            (
                "curr_played_negative",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 46, "context_frames": 0, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": -4, "context_frames": 22, "audio_sample_rate": sr},
                wave,
                wave,
                False,
            ),
            (
                "prev_frames_le_ctx_played_omitted",
                {"index": 1, "stem": store.stem(1), "frames": 22, "context_frames": 22, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": 24, "context_frames": 22, "audio_sample_rate": sr},
                wave,
                wave,
                True,
            ),
            (
                "curr_frames_le_ctx_played_omitted",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 46, "context_frames": 0, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 20, "context_frames": 22, "audio_sample_rate": sr},
                wave,
                wave,
                False,
            ),
            (
                "empty_prev_waveform",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 46, "context_frames": 0, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": 24, "context_frames": 22, "audio_sample_rate": sr},
                empty_wave,
                wave,
                True,
            ),
            (
                "empty_curr_waveform",
                {"index": 1, "stem": store.stem(1), "frames": 46, "played": 46, "context_frames": 0, "audio_sample_rate": sr},
                {"index": 2, "stem": store.stem(2), "frames": 46, "played": 24, "context_frames": 22, "audio_sample_rate": sr},
                wave,
                empty_wave,
                True,
            ),
        ]

        for label, prev_entry, curr_entry, prev_wave, curr_wave, expect_ol_unavailable in cases:
            with self.subTest(case=label):
                folder = self.tmp / f"audio_seam_{label}"
                self._save_audio_seam_pair(
                    folder,
                    prev_entry=prev_entry,
                    curr_entry=curr_entry,
                    prev_wave=prev_wave,
                    curr_wave=curr_wave,
                )
                aj, ol = benchmark._evaluate_audio_seams(str(folder), prev_entry, curr_entry)
                self.assertEqual(aj["status"], "unavailable")
                self.assertIsNone(aj["rms_step_db"])
                if expect_ol_unavailable:
                    self.assertEqual(ol["status"], "unavailable")
                    self.assertIsNone(ol["delay_samples"])

    def test_audio_seam_played_fallback_and_clamping(self):
        """When played is omitted, fall back to frames - context_frames; when both omitted, use waveform length."""
        sr = 8000
        # 60-frame waveform, but frames=46 with played omitted -> should cap at frame 46, not frame 60.
        total_60 = timing.sample_at_frame(60, sr)
        end_46 = timing.sample_at_frame(46, sr)
        t = np.arange(total_60, dtype=np.float64) / sr
        prev_wave = np.where(
            np.arange(total_60) < end_46,
            0.8 * np.sin(2.0 * np.pi * 220.0 * t),
            0.1 * np.sin(2.0 * np.pi * 220.0 * t),
        )[None, :]
        # Successor waveform shorter than expected (only 30 frames saved while frames=46, ctx=22 -> 8 played frames).
        short_curr_wave = (0.1 * np.sin(2.0 * np.pi * 220.0 * t[:timing.sample_at_frame(30, sr)]))[None, :]

        folder = self.tmp / "audio_seam_fallback"
        prev_entry = {"index": 1, "stem": store.stem(1), "frames": 46, "context_frames": 0, "audio_sample_rate": sr}
        curr_entry = {"index": 2, "stem": store.stem(2), "frames": 46, "context_frames": 22, "audio_sample_rate": sr}
        self._save_audio_seam_pair(
            folder,
            prev_entry=prev_entry,
            curr_entry=curr_entry,
            prev_wave=prev_wave,
            curr_wave=short_curr_wave,
        )
        aj, _ol = benchmark._evaluate_audio_seams(str(folder), prev_entry, curr_entry)
        self.assertEqual(aj["status"], "partial")
        self.assertAlmostEqual(aj["rms_step_db"], 20.0 * math.log10(0.1 / 0.8), delta=0.25)

        # Both played and frames omitted -> uses full waveform after context_frames.
        folder_no_fields = self.tmp / "audio_seam_no_fields"
        prev_nf = {"index": 1, "stem": store.stem(1), "context_frames": 0, "audio_sample_rate": sr}
        curr_nf = {"index": 2, "stem": store.stem(2), "context_frames": 22, "audio_sample_rate": sr}
        curr_full_wave = (0.1 * np.sin(2.0 * np.pi * 220.0 * t))[None, :]
        self._save_audio_seam_pair(
            folder_no_fields,
            prev_entry=prev_nf,
            curr_entry=curr_nf,
            prev_wave=prev_wave,
            curr_wave=curr_full_wave,
        )
        aj_nf, _ol_nf = benchmark._evaluate_audio_seams(str(folder_no_fields), prev_nf, curr_nf)
        self.assertEqual(aj_nf["status"], "ok")
        self.assertAlmostEqual(aj_nf["rms_step_db"], 0.0, delta=0.25)


class PluginRegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h3c-plugin-test-"))
        self.seq_dir = _build_sequence_fixture(self.tmp / "seq", include_artifacts=False)

    def tearDown(self):
        benchmark.unregister_metric("custom_luma_ratio")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_custom_plugin_executes_and_missing_optional_plugins_mark_unavailable(self):
        def custom_luma_ratio(anchor_frames, seg_frames, context):
            a_mean = float(np.mean(anchor_frames))
            s_mean = float(np.mean(seg_frames))
            return {"status": "ok", "score": round(s_mean / max(a_mean, 1.0), 4), "segment": context["segment"]}

        benchmark.register_metric("custom_luma_ratio", custom_luma_ratio, description="Test custom plugin")
        self.assertIn("custom_luma_ratio", benchmark.list_metrics())

        from unittest import mock

        real_import = __import__

        def _block_optional_plugins(name, globals=None, locals=None, fromlist=(), level=0):
            top = str(name).split(".")[0]
            if top in ("skimage", "torchmetrics", "lpips", "insightface", "facenet_pytorch"):
                raise ImportError(f"Simulated missing optional dependency: {name}")
            return real_import(name, globals, locals, fromlist, level)

        with mock.patch("builtins.__import__", side_effect=_block_optional_plugins):
            report = benchmark.evaluate_sequence(
                self.seq_dir,
                every=8,
                plugins=["custom_luma_ratio", "ssim", "lpips", "face_similarity", "nonexistent_metric"],
            )
        self.assertEqual(report["plugins"]["custom_luma_ratio"]["status"], "ok")
        self.assertIsNotNone(report["plugins"]["custom_luma_ratio"]["mean_score"])

        # Missing optional libraries must return explicit "unavailable" without failing core benchmark.
        for missing_name in ("ssim", "lpips", "face_similarity", "nonexistent_metric"):
            self.assertEqual(report["plugins"][missing_name]["status"], "unavailable")
            self.assertTrue(report["plugins"][missing_name].get("reason"))
        self.assertEqual(report["summary"]["segment_count"], 3)

    def test_heavy_optional_plugin_models_are_cached_across_segments(self):
        import types
        from unittest import mock

        benchmark.clear_plugin_model_cache()
        self.addCleanup(benchmark.clear_plugin_model_cache)

        lpips_inits = []
        lpips_evals = 0
        lpips_calls = 0

        class FakeLPIPS:
            def __init__(self, net="alex"):
                lpips_inits.append(net)

            def eval(self):
                nonlocal lpips_evals
                lpips_evals += 1
                return self

            def __call__(self, ta, tb):
                nonlocal lpips_calls
                lpips_calls += 1
                return torch.tensor([0.125], dtype=torch.float32)

        fake_lpips = types.ModuleType("lpips")
        fake_lpips.LPIPS = FakeLPIPS

        face_inits = []
        face_prepares = []
        face_gets = 0

        class FakeFace:
            def __init__(self, emb):
                self.normed_embedding = np.asarray(emb, dtype=np.float32)

        class FakeFaceAnalysis:
            def __init__(self, name="buffalo_l", providers=None):
                face_inits.append((name, tuple(providers or ())))

            def prepare(self, ctx_id=-1, det_size=(320, 320)):
                face_prepares.append((ctx_id, det_size))

            def get(self, _bgr):
                nonlocal face_gets
                face_gets += 1
                return [FakeFace([1.0, 0.0, 0.0])]

        fake_insightface = types.ModuleType("insightface")
        fake_insightface_app = types.ModuleType("insightface.app")
        fake_insightface_app.FaceAnalysis = FakeFaceAnalysis
        fake_insightface.app = fake_insightface_app

        with mock.patch.dict(
            sys.modules,
            {
                "lpips": fake_lpips,
                "insightface": fake_insightface,
                "insightface.app": fake_insightface_app,
            },
        ):
            report1 = benchmark.evaluate_sequence(self.seq_dir, every=8, plugins=["lpips", "face_similarity"])
            report2 = benchmark.evaluate_sequence(self.seq_dir, every=8, plugins=["lpips", "face_similarity"])

            self.assertEqual(report1["plugins"]["lpips"]["status"], "ok")
            self.assertAlmostEqual(report1["plugins"]["lpips"]["mean_score"], 0.125, places=6)
            self.assertEqual(report1["plugins"]["face_similarity"]["status"], "ok")
            self.assertAlmostEqual(report1["plugins"]["face_similarity"]["mean_score"], 1.0, places=6)
            self.assertEqual(report2["plugins"]["lpips"]["status"], "ok")
            self.assertEqual(report2["plugins"]["face_similarity"]["status"], "ok")

            # Both heavy models must be initialized only once across all 3 segments and both runs.
            self.assertEqual(lpips_inits, ["alex"])
            self.assertEqual(lpips_evals, 1)
            self.assertGreaterEqual(lpips_calls, 6)
            self.assertEqual(face_inits, [("buffalo_l", ("CPUExecutionProvider",))])
            self.assertEqual(face_prepares, [(-1, (320, 320))])
            self.assertGreaterEqual(face_gets, 12)

            # Clearing the cache forces lazy re-initialization on the next call.
            benchmark.clear_plugin_model_cache()
            benchmark.evaluate_sequence(self.seq_dir, every=8, plugins=["lpips", "face_similarity"])
            self.assertEqual(len(lpips_inits), 2)
            self.assertEqual(len(face_inits), 2)
            self.assertEqual(len(face_prepares), 2)

    def test_plugin_summary_excludes_anchor_self_comparison_when_non_anchor_exists(self):
        scores_by_seg = {1: 1.0, 2: 0.6, 3: 0.4}

        def anchor_aware_plugin(_anchor_frames, _seg_frames, ctx):
            return {"status": "ok", "score": scores_by_seg[ctx["segment"]]}

        report = benchmark.evaluate_sequence(self.seq_dir, every=8, plugins={"sim": anchor_aware_plugin})
        # Segment 1 is the anchor (score 1.0); mean/min/max must reflect only non-anchor segments (0.6, 0.4).
        self.assertAlmostEqual(report["plugins"]["sim"]["mean_score"], 0.5, places=6)
        self.assertAlmostEqual(report["plugins"]["sim"]["min_score"], 0.4, places=6)
        self.assertAlmostEqual(report["plugins"]["sim"]["max_score"], 0.6, places=6)

        # When every segment is its own anchor (single-segment sequence), fall back to all scored segments.
        single_dir = self.tmp / "single_seg"
        single_dir.mkdir(parents=True, exist_ok=True)
        frames = _moving_color_frames(24, base_rgb=(120, 120, 120))
        _write_rgb_mp4(single_dir / "seg_0001.mp4", frames, fps=24)
        manifest = {
            "version": 1,
            "name": "single",
            "segments": [{
                "index": 1,
                "stem": "seg_0001",
                "frames": 24,
                "played": 24,
                "context_frames": 0,
                "carried_audio": False,
                "audio_sample_rate": None,
                "video": {"file": "seg_0001.mp4", "fps": 24, "frames": 24, "width": 96, "height": 64},
                "timeline": {"box": "b001", "new_scene": False},
            }],
            "takes": [],
        }
        (single_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        single_rep = benchmark.evaluate_sequence(single_dir, every=8, plugins={"sim": anchor_aware_plugin})
        self.assertAlmostEqual(single_rep["plugins"]["sim"]["mean_score"], 1.0, places=6)


class GateEvaluatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h3c-gates-test-"))
        self.video_only_dir = _build_sequence_fixture(self.tmp / "vo", include_artifacts=False, drift_step=6)
        self.full_base_dir = _build_sequence_fixture(self.tmp / "fb", include_artifacts=True, drift_step=16)
        self.full_cand_dir = _build_sequence_fixture(self.tmp / "fc", include_artifacts=True, drift_step=4)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fail_closed_on_missing_metrics_and_allow_missing_opt_in(self):
        report = benchmark.evaluate_sequence(self.video_only_dir, every=8)
        self.assertIsNone(report["summary"]["max_overlap_mad"])
        self.assertIsNone(report["summary"]["max_audio_rms_step_db"])

        res = benchmark.evaluate_gates(report, {"max_overlap_mad": 0.05, "max_audio_rms_step_db": 6.0})
        self.assertFalse(res["passed"])
        self.assertEqual(len(res["failures"]), 2)
        self.assertTrue(all(not c["passed"] and c.get("reason") for c in res["checks"]))

        # Explicit opt-in allows skipping missing optional metrics.
        res_opt = benchmark.evaluate_gates(
            report,
            {"max_overlap_mad": 0.05, "max_audio_rms_step_db": 6.0},
            allow_missing=True,
        )
        self.assertTrue(res_opt["passed"])
        self.assertEqual(res_opt["failures"], [])
        self.assertTrue(all(c.get("skipped") for c in res_opt["checks"]))

    def test_fail_closed_on_unknown_key_and_missing_report(self):
        report = benchmark.evaluate_sequence(self.video_only_dir, every=8)
        # Misspelled keys always fail closed, even with allow_missing=True.
        res = benchmark.evaluate_gates(report, {"max_delta_ee": 5.0}, allow_missing=True)
        self.assertFalse(res["passed"])
        self.assertIn("Unknown gate threshold key", res["failures"][0])

        # None report fails closed when gates are configured.
        res_none = benchmark.evaluate_gates(None, {"max_delta_e": 5.0})
        self.assertFalse(res_none["passed"])
        self.assertTrue(res_none["failures"])

    def test_upper_lower_plugin_and_baseline_regression_gates(self):
        def sim_plugin(_a, seg_frames, _ctx):
            return {"status": "ok", "score": round(float(np.mean(seg_frames)) / 255.0, 4)}

        base_rep = benchmark.evaluate_sequence(self.full_base_dir, every=8, plugins={"sim": sim_plugin})
        cand_rep = benchmark.evaluate_sequence(self.full_cand_dir, every=8, plugins={"sim": sim_plugin})

        # Upper-bound, lower-bound, plugin, and baseline-relative gates all pass when candidate is better.
        res_pass = benchmark.evaluate_gates(
            cand_rep,
            {
                "max_chroma_step": 20.0,
                "max_audio_rms_step_db": 20.0,
                "min_audio_overlap_correlation": 0.5,
                "min_motion_speed_ratio": 0.2,
                "max_motion_speed_ratio": 5.0,
                "min_plugin:sim": 0.2,
                "max_delta:mean_delta_e76": 0.0,
                "min_delta:plugin:sim": 0.0,
            },
            baseline=base_rep,
            regression_thresholds={"max_delta_e": 0.5, "min_plugin:sim": 0.05},
        )
        self.assertTrue(res_pass["passed"], res_pass["failures"])

        # Lower-bound failure and regression failure when reversed (drifting base evaluated against good cand).
        res_fail = benchmark.evaluate_gates(
            base_rep,
            {"min_plugin:sim": 0.99},
            baseline=cand_rep,
            regression_thresholds={"max_delta_e": 0.5},
        )
        self.assertFalse(res_fail["passed"])
        self.assertEqual(len(res_fail["failures"]), 2)

        # Baseline-relative gate without baseline fails closed.
        res_no_base = benchmark.evaluate_gates(cand_rep, {"max_delta:mean_delta_e76": 1.0})
        self.assertFalse(res_no_base["passed"])
        self.assertIn("baseline", res_no_base["failures"][0].lower())

    def test_fail_closed_on_non_finite_limits_and_json_safe_output(self):
        base_rep = benchmark.evaluate_sequence(self.full_base_dir, every=8)
        cand_rep = benchmark.evaluate_sequence(self.full_cand_dir, every=8)

        for bad_val in (float("inf"), float("-inf"), float("nan"), True, False, 10**400):
            res = benchmark.evaluate_gates(
                cand_rep,
                {"max_delta_e": bad_val},
                baseline=base_rep,
                regression_thresholds={"max_mean_delta_e": bad_val},
                allow_missing=True,
            )
            self.assertFalse(res["passed"])
            self.assertEqual(len(res["failures"]), 2)
            for reason in res["failures"]:
                self.assertIn("finite", reason.lower())
            for chk in res["checks"]:
                self.assertFalse(chk["passed"])
                self.assertIsNone(chk["limit"])
                self.assertIn("finite", chk["reason"].lower())
            # Must be strictly JSON-serializable without NaN/Infinity tokens.
            dumped = json.dumps(res, allow_nan=False)
            self.assertIn('"passed": false', dumped)
            md = benchmark.format_markdown({**cand_rep, "gates": res})
            self.assertIn("## Gates (FAILED)", md)

    def test_parse_gate_arguments_rejects_non_finite_bool_and_overflow_cli_flags(self):
        import argparse

        parser = argparse.ArgumentParser()
        benchmark.add_gate_arguments(parser)

        self.assertEqual(len(benchmark._CLI_GATE_FLAGS), 30)
        for flag, dest, _help in benchmark._CLI_GATE_FLAGS:
            for argv in ([flag, "inf"], [f"{flag}=-inf"], [flag, "nan"]):
                args = parser.parse_args(argv)
                with self.assertRaises(ValueError, msg=f"Expected ValueError for {argv}") as ctx:
                    benchmark.parse_gate_arguments(args)
                self.assertIn("finite", str(ctx.exception).lower())

            for bad_bool in (True, False):
                ns = argparse.Namespace(**{dest: bad_bool})
                with self.assertRaises(ValueError, msg=f"Expected ValueError for {flag}={bad_bool!r}") as ctx:
                    benchmark.parse_gate_arguments(ns)
                self.assertIn("numeric", str(ctx.exception).lower())

            ns_overflow = argparse.Namespace(**{dest: 10**400})
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {flag}=10**400") as ctx:
                benchmark.parse_gate_arguments(ns_overflow)
            self.assertIn("finite", str(ctx.exception).lower())

        # Direct _finite_float checks
        for bad in (None, True, False, 10**400, float("inf"), float("-inf"), float("nan"), "bad"):
            self.assertIsNone(benchmark._finite_float(bad))
        self.assertEqual(benchmark._finite_float(0.0), 0.0)
        self.assertEqual(benchmark._finite_float("2.5"), 2.5)

    def test_fail_closed_on_non_finite_metric_values_even_with_allow_missing(self):
        base_ok = {
            "summary": {"max_delta_e76": 4.0, "mean_delta_e76": 2.0},
            "plugins": {"ssim": {"status": "ok", "mean_score": 0.9}},
        }
        cand_ok = {
            "summary": {"max_delta_e76": 3.0, "mean_delta_e76": 1.5},
            "plugins": {"ssim": {"status": "ok", "mean_score": 0.95}},
        }

        for bad_metric in (float("nan"), float("inf"), float("-inf"), True, False, "corrupt", 10**400):
            bad_summary_rep = {
                "summary": {"max_delta_e76": bad_metric, "mean_delta_e76": bad_metric},
                "plugins": {"ssim": {"status": "ok", "mean_score": bad_metric}},
            }
            # Absolute gates on corrupted summary & plugin must fail closed even under allow_missing=True.
            res_abs = benchmark.evaluate_gates(
                bad_summary_rep,
                {"max_delta_e": 10.0, "min_ssim": 0.5},
                allow_missing=True,
            )
            self.assertFalse(res_abs["passed"], f"Expected fail closed for {bad_metric!r}")
            self.assertEqual(len(res_abs["failures"]), 2)
            for chk in res_abs["checks"]:
                self.assertFalse(chk["passed"])
                self.assertNotIn("skipped", chk)
                self.assertIsNone(chk["actual"])
            json.dumps(res_abs, allow_nan=False)

            # Baseline-relative gates must fail closed when candidate OR baseline has corrupted metrics.
            res_cand_bad = benchmark.evaluate_gates(
                bad_summary_rep,
                {"max_delta:mean_delta_e76": 1.0},
                baseline=base_ok,
                regression_thresholds={"max_delta_e": 0.5, "min_ssim": 0.05},
                allow_missing=True,
            )
            self.assertFalse(res_cand_bad["passed"], f"Expected candidate fail closed for {bad_metric!r}")
            self.assertEqual(len(res_cand_bad["failures"]), 3)
            self.assertTrue(all(not c["passed"] and "skipped" not in c for c in res_cand_bad["checks"]))
            json.dumps(res_cand_bad, allow_nan=False)

            res_base_bad = benchmark.evaluate_gates(
                cand_ok,
                {"max_delta:mean_delta_e76": 1.0},
                baseline=bad_summary_rep,
                regression_thresholds={"max_delta_e": 0.5, "min_ssim": 0.05},
                allow_missing=True,
            )
            self.assertFalse(res_base_bad["passed"], f"Expected baseline fail closed for {bad_metric!r}")
            self.assertEqual(len(res_base_bad["failures"]), 3)
            self.assertTrue(all(not c["passed"] and "skipped" not in c for c in res_base_bad["checks"]))
            json.dumps(res_base_bad, allow_nan=False)

    def test_fail_closed_on_negative_regression_limits_while_keeping_zero_valid(self):
        base_rep = {
            "summary": {"max_delta_e76": 5.0},
            "plugins": {"ssim": {"status": "ok", "mean_score": 0.85}},
        }
        cand_same = {
            "summary": {"max_delta_e76": 5.0},
            "plugins": {"ssim": {"status": "ok", "mean_score": 0.85}},
        }
        cand_worse = {
            "summary": {"max_delta_e76": 5.2},
            "plugins": {"ssim": {"status": "ok", "mean_score": 0.80}},
        }

        # Negative regression limits fail closed even with allow_missing=True.
        res_neg = benchmark.evaluate_gates(
            cand_same,
            {"max_regression:max_delta_e76": -0.5},
            baseline=base_rep,
            regression_thresholds={"max_delta_e": -0.5, "min_ssim": -0.1},
            allow_missing=True,
        )
        self.assertFalse(res_neg["passed"])
        self.assertEqual(len(res_neg["failures"]), 3)
        for reason in res_neg["failures"]:
            self.assertIn(">= 0", reason)
            self.assertIn("max_delta:", reason)
            self.assertIn("min_delta:", reason)

        # 0.0 regression limit remains valid (zero allowed regression).
        res_zero_pass = benchmark.evaluate_gates(
            cand_same,
            None,
            baseline=base_rep,
            regression_thresholds={"max_delta_e": 0.0, "min_ssim": 0.0},
        )
        self.assertTrue(res_zero_pass["passed"], res_zero_pass["failures"])
        for chk in res_zero_pass["checks"]:
            self.assertEqual(chk["limit"], 0.0)
            self.assertFalse(math.copysign(1.0, chk["limit"]) < 0.0)

        res_zero_fail = benchmark.evaluate_gates(
            cand_worse,
            None,
            baseline=base_rep,
            regression_thresholds={"max_delta_e": 0.0, "min_ssim": 0.0},
        )
        self.assertFalse(res_zero_fail["passed"])
        self.assertEqual(len(res_zero_fail["failures"]), 2)

    def test_drift_slope_absolute_bidirectional_and_legacy_fallback_gates(self):
        good_rep = {
            "slopes": {
                "delta_e76": 0.35,
                "lightness": -0.20,
                "texture": -0.002,
                "crackle": 0.000008,
                "saturation": -0.005,
                "crush16": 0.003,
            },
            "summary": {},
        }

        # All 6 primary directional slope gates + 3 upper-bound positive-drift gates pass.
        res_pass = benchmark.evaluate_gates(
            good_rep,
            {
                "max_delta_e_slope": 0.5,
                "max_crackle_slope": 0.00001,
                "max_crush16_slope": 0.01,
                "min_lightness_slope": -0.5,
                "min_saturation_slope": -0.02,
                "min_texture_slope": -0.01,
                "max_lightness_slope": 0.5,
                "max_saturation_slope": 0.02,
                "max_texture_slope": 0.01,
            },
        )
        self.assertTrue(res_pass["passed"], res_pass["failures"])
        self.assertEqual(len(res_pass["checks"]), 9)

        # Primary directional failures (worsening drift) + positive-drift upper-bound failures.
        bad_primary = {
            "slopes": {
                "delta_e76": 0.9,
                "lightness": -0.8,
                "texture": -0.05,
                "crackle": 0.000025,
                "saturation": -0.04,
                "crush16": 0.02,
            },
        }
        res_fail_primary = benchmark.evaluate_gates(
            bad_primary,
            {
                "max_delta_e_slope": 0.5,
                "max_crackle_slope": 0.00001,
                "max_crush16_slope": 0.01,
                "min_lightness_slope": -0.5,
                "min_saturation_slope": -0.02,
                "min_texture_slope": -0.01,
            },
        )
        self.assertFalse(res_fail_primary["passed"])
        self.assertEqual(len(res_fail_primary["failures"]), 6)
        # Small crackle slope failure message must retain readable 8-digit precision (not 0.0000).
        crackle_fail = next(f for f in res_fail_primary["failures"] if "Crackle slope" in f)
        self.assertIn("0.00002500", crackle_fail)
        self.assertIn("0.00001000", crackle_fail)

        # Bidirectional upper bounds catch positive overexposure / oversaturation / over-sharpening drift.
        bad_positive = {
            "slopes": {
                "lightness": 0.75,
                "saturation": 0.06,
                "texture": 0.04,
            },
        }
        res_fail_pos = benchmark.evaluate_gates(
            bad_positive,
            {
                "min_lightness_slope": -0.5,
                "max_lightness_slope": 0.5,
                "min_saturation_slope": -0.02,
                "max_saturation_slope": 0.02,
                "min_texture_slope": -0.01,
                "max_texture_slope": 0.01,
            },
        )
        self.assertFalse(res_fail_pos["passed"])
        failed_gates = [c["gate"] for c in res_fail_pos["checks"] if not c["passed"]]
        self.assertEqual(
            failed_gates,
            ["max_lightness_slope", "max_saturation_slope", "max_texture_slope"],
        )

        # Legacy fallback reads report["summary"]["slopes"][field] when top-level report["slopes"] is absent.
        legacy_rep = {
            "summary": {
                "slopes": {
                    "delta_e76": 0.25,
                    "lightness": -0.15,
                    "crackle": 0.000004,
                }
            }
        }
        res_legacy = benchmark.evaluate_gates(
            legacy_rep,
            {
                "max_delta_e_slope": 0.5,
                "min_lightness_slope": -0.3,
                "max_crackle_slope": 0.00001,
            },
        )
        self.assertTrue(res_legacy["passed"], res_legacy["failures"])

    def test_drift_slope_delta_and_regression_gates_all_six_metrics(self):
        base_rep = {
            "slopes": {
                "delta_e76": 0.50,
                "lightness": -0.40,
                "texture": -0.010,
                "crackle": 0.00000500,
                "saturation": -0.010,
                "crush16": 0.010,
            }
        }
        # Candidate improves across all 6 drift slopes vs baseline.
        cand_better = {
            "slopes": {
                "delta_e76": 0.20,
                "lightness": -0.10,
                "texture": -0.002,
                "crackle": 0.00000100,
                "saturation": -0.003,
                "crush16": 0.002,
            }
        }
        # Candidate regresses across all 6 drift slopes vs baseline.
        cand_worse = {
            "slopes": {
                "delta_e76": 0.95,
                "lightness": -0.95,
                "texture": -0.050,
                "crackle": 0.00000850,
                "saturation": -0.050,
                "crush16": 0.040,
            }
        }

        # Pass with slope:<metric> and <metric>_slope in max_delta, min_delta, max_regression, and regression_thresholds.
        res_pass = benchmark.evaluate_gates(
            cand_better,
            {
                "max_delta:slope:delta_e76": 0.0,
                "max_delta:crackle_slope": 0.0,
                "max_delta:slope:crush16": 0.0,
                "min_delta:slope:lightness": 0.0,
                "min_delta:saturation_slope": 0.0,
                "min_delta:slope:texture": 0.0,
                "max_regression:slope:delta_e76": 0.1,
                "max_regression:lightness_slope": 0.1,
                "max_regression:slope:texture": 0.005,
                "max_regression:crackle_slope": 0.000001,
                "max_regression:slope:saturation": 0.005,
                "max_regression:crush16_slope": 0.005,
            },
            baseline=base_rep,
            regression_thresholds={
                "slope:delta_e76": 0.1,
                "slope:lightness": 0.1,
                "slope:texture": 0.005,
                "slope:crackle": 0.000001,
                "slope:saturation": 0.005,
                "slope:crush16": 0.005,
            },
        )
        self.assertTrue(res_pass["passed"], res_pass["failures"])
        self.assertEqual(len(res_pass["checks"]), 18)

        # All 6 regression gates fail when candidate regresses; crackle retains 8-digit delta precision.
        res_fail = benchmark.evaluate_gates(
            cand_worse,
            {
                "max_regression:slope:delta_e76": 0.1,
                "max_regression:slope:lightness": 0.1,
                "max_regression:slope:texture": 0.005,
                "max_regression:slope:crackle": 0.000001,
                "max_regression:slope:saturation": 0.005,
                "max_regression:slope:crush16": 0.005,
            },
            baseline=base_rep,
        )
        self.assertFalse(res_fail["passed"])
        self.assertEqual(len(res_fail["failures"]), 6)
        crackle_chk = next(c for c in res_fail["checks"] if c["gate"] == "max_regression:slope:crackle")
        self.assertAlmostEqual(crackle_chk["actual"], 0.0000035, places=8)
        self.assertIn("+0.00000350", crackle_chk["reason"])
        self.assertIn("+0.00000100", crackle_chk["reason"])

        # Markdown formatting also preserves 8-digit precision for crackle slope gates.
        md = benchmark.format_markdown({**cand_worse, "gates": res_fail})
        self.assertIn("0.00000350", md)

    def test_drift_slope_missing_single_segment_invalid_keys_and_non_finite_fail_closed(self):
        # Single-segment sequence report produces None for all slopes.
        single_rep = {
            "slopes": {
                "delta_e76": None,
                "lightness": None,
                "texture": None,
                "crackle": None,
                "saturation": None,
                "crush16": None,
            },
            "summary": {
                "slopes": {
                    "delta_e76": None,
                    "lightness": None,
                    "texture": None,
                    "crackle": None,
                    "saturation": None,
                    "crush16": None,
                }
            },
        }
        # Default allow_missing=False fails closed on None slopes.
        res_closed = benchmark.evaluate_gates(
            single_rep,
            {"max_delta_e_slope": 0.8, "min_lightness_slope": -0.5},
            allow_missing=False,
        )
        self.assertFalse(res_closed["passed"])
        self.assertEqual(len(res_closed["failures"]), 2)
        self.assertTrue(all("missing or unmeasured" in f for f in res_closed["failures"]))

        # allow_missing=True skips None slopes cleanly.
        res_skip = benchmark.evaluate_gates(
            single_rep,
            {"max_delta_e_slope": 0.8, "min_lightness_slope": -0.5},
            baseline=single_rep,
            regression_thresholds={"slope:delta_e76": 0.2},
            allow_missing=True,
        )
        self.assertTrue(res_skip["passed"], res_skip["failures"])
        self.assertEqual(len(res_skip["checks"]), 3)
        self.assertTrue(all(c.get("skipped") is True for c in res_skip["checks"]))

        # Unknown / misspelled slope keys always fail closed even with allow_missing=True.
        res_unknown = benchmark.evaluate_gates(
            single_rep,
            {
                "slope:unknown": 0.5,
                "max_foo_slope": 0.5,
                "max_delta:slope:unknown": 0.2,
                "min_delta:unknown_slope": -0.2,
                "max_regression:slope:unknown": 0.2,
            },
            baseline=single_rep,
            regression_thresholds={"slope:unknown": 0.2, "foo_slope": 0.2},
            allow_missing=True,
        )
        self.assertFalse(res_unknown["passed"])
        self.assertEqual(len(res_unknown["failures"]), 7)
        for reason in res_unknown["failures"]:
            self.assertIn("Unknown gate threshold key", reason)

        # Non-finite / non-numeric slope values fail closed even with allow_missing=True.
        for bad_val in (float("nan"), float("inf"), float("-inf"), True, "bad"):
            corrupt_rep = {"slopes": {"delta_e76": bad_val}}
            res_bad = benchmark.evaluate_gates(corrupt_rep, {"max_delta_e_slope": 1.0}, allow_missing=True)
            self.assertFalse(res_bad["passed"])
            self.assertNotIn("skipped", res_bad["checks"][0])

        # Negative regression limits on slope gates fail closed.
        valid_rep = {"slopes": {"delta_e76": 0.3, "lightness": -0.2}}
        res_neg = benchmark.evaluate_gates(
            valid_rep,
            {"max_regression:slope:delta_e76": -0.1},
            baseline=valid_rep,
            regression_thresholds={"slope:lightness": -0.1},
            allow_missing=True,
        )
        self.assertFalse(res_neg["passed"])
        self.assertEqual(len(res_neg["failures"]), 2)
        for reason in res_neg["failures"]:
            self.assertIn(">= 0", reason)


class MeasureCLITest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h3c-measure-cli-"))
        self.base_dir = _build_sequence_fixture(self.tmp / "arm_base", name="arm_base", include_artifacts=False, drift_step=18)
        self.cand_dir = _build_sequence_fixture(self.tmp / "arm_cand", name="arm_cand", include_artifacts=False, drift_step=4)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_json_and_legacy_measure_api(self):
        rows = measure_cli.measure(str(self.base_dir), every=8)
        self.assertEqual(len(rows), 3)
        for key in ("segment", "texture", "texture_ratio", "words", "holds", "lab", "delta_e76", "saturation", "crush16"):
            self.assertIn(key, rows[0])

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = measure_cli.main([str(self.base_dir), "--every", "8"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["summary"]["segment_count"], 3)
        self.assertIn("slopes", parsed)

    def test_markdown_and_compare_diff(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = measure_cli.main([
                str(self.cand_dir),
                "--every", "8",
                "--format", "markdown",
                "--compare", str(self.base_dir),
                "--plugin", "lpips",
            ])
        self.assertEqual(rc, 0)
        md = buf.getvalue()
        self.assertIn("# Temporal Stability Report: `arm_cand`", md)
        self.assertIn("## Linear Drift Slopes", md)
        self.assertIn("## Comparison vs `arm_base`", md)
        self.assertIn("`lpips`", md)
        self.assertIn("unavailable", md)

    def test_measure_cli_gates_and_exit_codes(self):
        # Passing threshold + regression gate -> exit code 0
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = measure_cli.main([
                str(self.cand_dir),
                "--every", "8",
                "--compare", str(self.base_dir),
                "--max-delta-e", "10.0",
                "--regression-gate", "max_delta_e=0.5",
            ])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["gates"]["passed"])

        # Failing threshold gate -> exit code 1 and Markdown includes gate section
        buf_fail = io.StringIO()
        with contextlib.redirect_stdout(buf_fail):
            rc_fail = measure_cli.main([
                str(self.base_dir),
                "--every", "8",
                "--format", "markdown",
                "--max-delta-e", "1.0",
            ])
        self.assertEqual(rc_fail, 1)
        self.assertIn("## Gates (FAILED)", buf_fail.getvalue())

        # Missing metric fails closed (exit code 1), unless --allow-missing-metrics is passed (exit code 0)
        buf_missing = io.StringIO()
        with contextlib.redirect_stdout(buf_missing):
            rc_missing = measure_cli.main([str(self.cand_dir), "--every", "8", "--max-overlap-mad", "0.05"])
        self.assertEqual(rc_missing, 1)
        self.assertFalse(json.loads(buf_missing.getvalue())["gates"]["passed"])

        buf_allow = io.StringIO()
        with contextlib.redirect_stdout(buf_allow):
            rc_allow = measure_cli.main([
                str(self.cand_dir),
                "--every", "8",
                "--max-overlap-mad", "0.05",
                "--allow-missing-metrics",
            ])
        self.assertEqual(rc_allow, 0)
        self.assertTrue(json.loads(buf_allow.getvalue())["gates"]["passed"])

    def test_measure_cli_rejects_non_finite_gate_flags(self):
        for gate_argv in (["--max-delta-e", "inf"], ["--max-delta-e=-inf"], ["--max-delta-e", "nan"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as ctx:
                    measure_cli.main([str(self.cand_dir), *gate_argv])
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("finite", err.getvalue().lower())

    def test_measure_cli_drift_slope_flags_pass_fail_and_regression(self):
        # Passing all 6 slope CLI flags + slope regression gate on low-drift candidate vs high-drift baseline.
        buf_pass = io.StringIO()
        with contextlib.redirect_stdout(buf_pass):
            rc_pass = measure_cli.main([
                str(self.cand_dir),
                "--every", "8",
                "--compare", str(self.base_dir),
                "--max-delta-e-slope", "10.0",
                "--max-crackle-slope", "1.0",
                "--max-crush16-slope", "1.0",
                "--min-lightness-slope", "-10.0",
                "--min-saturation-slope", "-1.0",
                "--min-texture-slope", "-1.0",
                "--regression-gate", "slope:delta_e76=0.2",
            ])
        self.assertEqual(rc_pass, 0)
        parsed_pass = json.loads(buf_pass.getvalue())
        self.assertTrue(parsed_pass["gates"]["passed"], parsed_pass["gates"]["failures"])
        self.assertEqual(len(parsed_pass["gates"]["checks"]), 7)

        # Failing slope gate on drifting base_dir -> exit code 1.
        buf_fail = io.StringIO()
        with contextlib.redirect_stdout(buf_fail):
            rc_fail = measure_cli.main([
                str(self.base_dir),
                "--every", "8",
                "--max-delta-e-slope", "0.1",
                "--min-lightness-slope", "-0.1",
            ])
        self.assertEqual(rc_fail, 1)
        parsed_fail = json.loads(buf_fail.getvalue())
        self.assertFalse(parsed_fail["gates"]["passed"])
        self.assertEqual(len(parsed_fail["gates"]["failures"]), 2)


class SmokeBenchmarkIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h3c-smoke-bench-"))
        self.scene = {
            "name": "t",
            "settings": {"context_frames": 22, "carry_audio": True},
            "timeline": {"version": 1, "boxes": [{"id": "a", "frames": 24, "seed": 1, "prompt": "p"}]},
        }
        self.graph = {"1": {"class_type": "H3C_Timeline", "inputs": {"width": 96}}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_smoke_attaches_benchmark_writes_report_md_and_evaluates_gates(self):
        root = self.tmp / "output"
        out = self.tmp / "smoke_out"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            drift = 20 if project.endswith("base") else 3
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=drift)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 2.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "prot": {"settings": {"context_frames": 22}}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta_e": 5.0},
        )

        self.assertIsNotNone(summary["arms"]["base"]["benchmark"])
        self.assertIsNotNone(summary["arms"]["prot"]["benchmark"])
        self.assertGreater(
            summary["arms"]["base"]["benchmark"]["summary"]["max_delta_e76"],
            summary["arms"]["prot"]["benchmark"]["summary"]["max_delta_e76"],
        )
        report_path = out / "report.md"
        self.assertTrue(report_path.is_file())
        self.assertEqual(summary["report"], str(report_path))
        md = report_path.read_text(encoding="utf-8")
        self.assertIn("Smoke Benchmark Comparison", md)
        self.assertIn("Deltas vs `base`", md)
        self.assertIn("`prot`", md)

        # Candidate-scoped gating (default): drifting `base` is reference-only, `prot` meets ceiling -> overall passes.
        self.assertIn("gates", summary)
        self.assertTrue(summary["gates"]["passed"])
        self.assertEqual(summary["gates"]["baseline_arm"], "base")
        self.assertEqual(summary["gates"]["gate_scope"], "candidates")
        self.assertEqual(summary["gates"]["gated_arms"], ["prot"])
        self.assertNotIn("base", summary["gates"]["arms"])
        self.assertTrue(summary["gates"]["arms"]["prot"]["passed"])

        # Explicit gate_scope="all" gates `base` too, so the drifting base arm fails the overall gate.
        summary_all = smoke.run(
            spec,
            self.graph,
            "s2",
            self.tmp / "smoke_out_all",
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta_e": 5.0},
            gate_scope="all",
        )
        self.assertFalse(summary_all["gates"]["passed"])
        self.assertFalse(summary_all["gates"]["arms"]["base"]["passed"])
        self.assertTrue(summary_all["gates"]["arms"]["prot"]["passed"])

    def test_smoke_fails_closed_on_failed_render_and_benchmark_error(self):
        root = self.tmp / "output_fail"
        out = self.tmp / "smoke_out_fail"

        def render_with_failure(server, graph, scene, project, cap):
            if project.endswith("prot"):
                yield {"seconds": 1.0, "status": "error", "info": ["render crashed"], "timeline": []}
                return
            folder = root / "h3_sequences" / project
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=10)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "prot": {}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render_with_failure,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta_e": 5.0},
        )
        self.assertFalse(summary["gates"]["passed"])
        self.assertIn("prot", summary["gates"]["arms"])
        self.assertFalse(summary["gates"]["arms"]["prot"]["passed"])
        self.assertTrue(summary["gates"]["arms"]["prot"]["failures"])

        # Benchmark exception during evaluation also fails closed.
        def failing_eval(_folder):
            raise ValueError("corrupt manifest")

        def render_ok(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=3)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        summary_err = smoke.run(
            spec,
            self.graph,
            "s2",
            self.tmp / "smoke_out_err",
            root,
            server="http://x",
            cap=60,
            render=render_ok,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            evaluate=failing_eval,
            thresholds={"max_delta_e": 5.0},
        )
        self.assertFalse(summary_err["gates"]["passed"])
        self.assertFalse(summary_err["gates"]["arms"]["prot"]["passed"])

        # Verify smoke.main() returns exit code 1 when gates fail closed.
        from unittest import mock

        spec_path = self.tmp / "s2_fail.json"
        graph_path = self.tmp / "graph.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")
        graph_path.write_text(json.dumps(self.graph), encoding="utf-8")
        buf = io.StringIO()
        with mock.patch.object(smoke, "run", return_value=summary), contextlib.redirect_stdout(buf):
            rc = smoke.main([
                "--spec", str(spec_path),
                "--graph", str(graph_path),
                "--output", str(root),
                "--out", str(out),
                "--max-delta-e", "5.0",
            ])
        self.assertEqual(rc, 1)

    def test_smoke_candidate_regression_gate_against_baseline(self):
        root = self.tmp / "output_reg"
        out = self.tmp / "smoke_out_reg"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            drift = 4 if project.endswith("base") else 18
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=drift)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "cand": {}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            regression_thresholds={"max_delta_e": 1.0},
            baseline_arm="base",
        )
        self.assertFalse(summary["gates"]["passed"])
        self.assertFalse(summary["gates"]["arms"]["cand"]["passed"])

    def test_smoke_no_measure_skips_benchmark_and_report_md(self):
        root = self.tmp / "output_nm"
        out = self.tmp / "smoke_out_nm"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=10)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "alt": {}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            measure=False,
        )
        self.assertNotIn("benchmark", summary["arms"]["base"])
        self.assertNotIn("report", summary)
        self.assertFalse((out / "report.md").exists())

    def test_smoke_gate_scope_all_evaluates_absolute_only_on_baseline_and_both_on_candidates(self):
        root = self.tmp / "output_all_reg"
        out = self.tmp / "smoke_out_all_reg"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            drift = 4 if project.endswith("base") else 3
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=drift)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "cand": {}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta_e": 15.0, "max_delta:mean_delta_e76": 1.0},
            regression_thresholds={"max_delta_e": 1.0},
            baseline_arm="base",
            gate_scope="all",
        )
        self.assertTrue(summary["gates"]["passed"], summary["gates"])
        self.assertEqual(summary["gates"]["gated_arms"], ["base", "cand"])
        base_gate = summary["gates"]["arms"]["base"]
        cand_gate = summary["gates"]["arms"]["cand"]
        self.assertTrue(base_gate["passed"])
        self.assertEqual(base_gate["failures"], [])
        self.assertFalse(any("requires a baseline report" in f for f in base_gate["failures"]))
        # Baseline evaluates absolute gate and marks baseline-relative gates as skipped
        base_abs_checks = [c for c in base_gate["checks"] if not c.get("skipped")]
        base_skipped_checks = [c for c in base_gate["checks"] if c.get("skipped")]
        self.assertEqual([c["gate"] for c in base_abs_checks], ["max_delta_e"])
        self.assertEqual(len(base_skipped_checks), 2)
        self.assertTrue(base_gate.get("notes"))
        # Candidate evaluates all 3 gates (absolute + delta + regression)
        self.assertTrue(cand_gate["passed"])
        self.assertEqual(len(cand_gate["checks"]), 3)
        self.assertFalse(any(c.get("skipped") for c in cand_gate["checks"]))

    def test_smoke_multi_arm_only_relative_gates_records_passing_skipped_baseline_entry(self):
        root = self.tmp / "output_base_rel_only"
        out = self.tmp / "smoke_out_base_rel_only"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=4)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "cand": {}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta:mean_delta_e76": 1.0},
            regression_thresholds={"max_delta_e": 1.0},
            baseline_arm="base",
            gate_scope="all",
        )
        self.assertTrue(summary["gates"]["passed"], summary["gates"])
        base_gate = summary["gates"]["arms"]["base"]
        cand_gate = summary["gates"]["arms"]["cand"]
        self.assertTrue(base_gate["passed"])
        self.assertEqual(base_gate["failures"], [])
        self.assertEqual(len(base_gate["checks"]), 2)
        self.assertTrue(all(c.get("skipped") and c.get("passed") for c in base_gate["checks"]))
        self.assertEqual(len(base_gate.get("notes") or []), 2)
        self.assertTrue(cand_gate["passed"])
        self.assertEqual(len(cand_gate["checks"]), 2)
        self.assertFalse(any(c.get("skipped") for c in cand_gate["checks"]))

    def test_smoke_baseline_only_relative_gating_fails_closed(self):
        root = self.tmp / "output_base_only_fail"
        out = self.tmp / "smoke_out_base_only_fail"

        def make_render(out_root):
            def render(server, graph, scene, project, cap):
                folder = out_root / "h3_sequences" / project
                _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=4)
                (folder / "full.mp4").write_bytes(project.encode())
                yield {
                    "seconds": 1.0,
                    "status": "success",
                    "info": [],
                    "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
                }
            return render

        spec = {"scene": self.scene, "arms": {"base": {}, "cand": {}}}
        # Case 1: explicit --gate-arm base with only relative/regression gates
        summary_explicit = smoke.run(
            spec,
            self.graph,
            "s2",
            out / "explicit",
            root / "explicit",
            server="http://x",
            cap=60,
            render=make_render(root / "explicit"),
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta:mean_delta_e76": 1.0},
            regression_thresholds={"max_delta_e": 1.0},
            baseline_arm="base",
            gate_arms=["base"],
        )
        self.assertFalse(summary_explicit["gates"]["passed"])
        self.assertTrue(summary_explicit["gates"].get("failures"))
        self.assertIn("non-baseline", summary_explicit["gates"]["failures"][0])

        # Case 2: single-arm render (--arm base --baseline-arm base --regression-gate ...)
        summary_single = smoke.run(
            spec,
            self.graph,
            "s2",
            out / "single",
            root / "single",
            server="http://x",
            cap=60,
            arms=["base"],
            render=make_render(root / "single"),
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            regression_thresholds={"max_delta_e": 1.0},
            baseline_arm="base",
        )
        self.assertFalse(summary_single["gates"]["passed"])
        self.assertTrue(summary_single["gates"].get("failures"))
        self.assertIn("non-baseline", summary_single["gates"]["failures"][0])

    def test_smoke_unknown_relative_and_regression_gate_keys_fail_closed_on_baseline(self):
        root = self.tmp / "output_typo_rel"
        out = self.tmp / "smoke_out_typo_rel"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=4)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "cand": {}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta_e": 15.0, "max_delta:mean_deltae": 1.0},
            regression_thresholds={"max_deltae": 1.0},
            baseline_arm="base",
            gate_scope="all",
        )
        self.assertFalse(summary["gates"]["passed"])
        base_gate = summary["gates"]["arms"]["base"]
        self.assertFalse(base_gate["passed"])
        self.assertTrue(any("Unknown gate threshold key" in f for f in base_gate["failures"]))
        self.assertEqual(
            len([c for c in base_gate["checks"] if not c["passed"]]),
            2,
        )

    def test_smoke_baseline_arm_rejects_negative_regression_and_non_finite_or_bool_limits(self):
        root = self.tmp / "output_base_hardening"
        out = self.tmp / "smoke_out_base_hardening"

        def make_render(out_root):
            def render(server, graph, scene, project, cap):
                folder = out_root / "h3_sequences" / project
                _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=4)
                (folder / "full.mp4").write_bytes(project.encode())
                yield {
                    "seconds": 1.0,
                    "status": "success",
                    "info": [],
                    "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
                }
            return render

        spec = {"scene": self.scene, "arms": {"base": {}, "cand": {}}}

        # 1. Negative regression limits fail closed on BOTH baseline and candidate arms under gate_scope="all".
        summary_neg = smoke.run(
            spec,
            self.graph,
            "s2",
            out / "neg",
            root / "neg",
            server="http://x",
            cap=60,
            render=make_render(root / "neg"),
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta_e": 15.0, "max_regression:mean_delta_e76": -0.5},
            regression_thresholds={"max_delta_e": -1.0},
            baseline_arm="base",
            gate_scope="all",
        )
        self.assertFalse(summary_neg["gates"]["passed"])
        for arm_name in ("base", "cand"):
            arm_gate = summary_neg["gates"]["arms"][arm_name]
            self.assertFalse(arm_gate["passed"], f"Expected {arm_name} to fail on negative regression limits")
            failed_checks = [c for c in arm_gate["checks"] if not c["passed"]]
            self.assertEqual(len(failed_checks), 2, arm_gate)
            for chk in failed_checks:
                self.assertNotIn("skipped", chk)
                self.assertIn(">= 0", chk["reason"])
            # Regression label normalized from absolute spec ("Regression Max ΔE76")
            reg_chk = next(c for c in failed_checks if c["gate"] == "regression:max_delta_e")
            self.assertTrue(reg_chk["label"].startswith("Regression "), reg_chk)
        json.dumps(summary_neg, allow_nan=False)

        # 2. Non-finite, bool, and non-numeric programmatic limits fail closed on baseline & candidate without crashing
        #    and keep summary.json strictly JSON-safe (no NaN/Infinity tokens).
        for idx, bad_val in enumerate((float("nan"), float("inf"), float("-inf"), True, False, "not-a-number")):
            case_out = out / f"bad_{idx}"
            case_root = root / f"bad_{idx}"
            summary_bad = smoke.run(
                spec,
                self.graph,
                "s2",
                case_out,
                case_root,
                server="http://x",
                cap=60,
                render=make_render(case_root),
                probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
                compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
                thresholds={"max_delta:mean_delta_e76": bad_val},
                regression_thresholds={"max_delta_e": bad_val},
                baseline_arm="base",
                gate_scope="all",
            )
            self.assertFalse(summary_bad["gates"]["passed"], f"Expected fail closed for {bad_val!r}")
            for arm_name in ("base", "cand"):
                arm_gate = summary_bad["gates"]["arms"][arm_name]
                self.assertFalse(arm_gate["passed"], f"Expected {arm_name} fail closed for {bad_val!r}")
                self.assertEqual(len(arm_gate["checks"]), 2)
                for chk in arm_gate["checks"]:
                    self.assertFalse(chk["passed"])
                    self.assertIsNone(chk["limit"])
                    self.assertNotIn("skipped", chk)
                    self.assertIn("finite", chk["reason"].lower())
            # Strictly JSON-safe (no NaN/Infinity emitted into summary or summary.json)
            json.dumps(summary_bad, allow_nan=False)
            raw_json = (case_out / "summary.json").read_text(encoding="utf-8")
            self.assertNotIn("NaN", raw_json)
            self.assertNotIn("Infinity", raw_json)

    def test_smoke_run_measure_false_with_gates_fails_closed(self):
        root = self.tmp / "output_nm_gates"
        out = self.tmp / "smoke_out_nm_gates"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "alt": {}}}
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            measure=False,
            thresholds={"max_delta_e": 5.0},
        )
        self.assertIn("gates", summary)
        self.assertFalse(summary["gates"]["passed"])
        self.assertTrue(summary["gates"].get("failures"))
        self.assertIn("measure=False", summary["gates"]["failures"][0])

        # CLI main() rejects --no-measure paired with --regression-gate as well
        spec_path = self.tmp / "s2_nm.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            smoke.main(["--spec", str(spec_path), "--no-measure", "--regression-gate", "max_delta_e=1.0"])
        self.assertNotEqual(ctx.exception.code, 0)
        self.assertIn("--no-measure", err.getvalue())

    def test_smoke_bidirectional_and_relative_drift_slope_gates_on_arms(self):
        root = self.tmp / "output_slope_gates"
        out = self.tmp / "smoke_out_slope_gates"

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            drift = 18 if project.endswith("base") else 3
            _build_sequence_fixture(folder, name=project, include_artifacts=False, drift_step=drift)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {
                "seconds": 1.0,
                "status": "success",
                "info": [],
                "timeline": [{"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}],
            }

        spec = {"scene": self.scene, "arms": {"base": {}, "cand": {}}}
        # Bidirectional lightness slope bounds + slope regression gate under gate_scope="all":
        # baseline evaluates absolute slope bounds and skips relative slope gate; candidate evaluates all.
        summary = smoke.run(
            spec,
            self.graph,
            "s2",
            out,
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={
                "min_lightness_slope": -25.0,
                "max_lightness_slope": 5.0,
                "max_delta:slope:delta_e76": 0.0,
            },
            regression_thresholds={"slope:delta_e76": 0.2},
            baseline_arm="base",
            gate_scope="all",
        )
        self.assertTrue(summary["gates"]["passed"], summary["gates"])
        base_gate = summary["gates"]["arms"]["base"]
        cand_gate = summary["gates"]["arms"]["cand"]
        self.assertTrue(base_gate["passed"])
        self.assertEqual(len([c for c in base_gate["checks"] if c.get("skipped")]), 2)
        self.assertTrue(cand_gate["passed"])
        self.assertEqual(len(cand_gate["checks"]), 4)
        self.assertFalse(any(c.get("skipped") for c in cand_gate["checks"]))

        # Unknown slope key & negative slope regression limit fail closed on baseline arm too.
        summary_bad = smoke.run(
            spec,
            self.graph,
            "s2",
            self.tmp / "smoke_out_slope_bad",
            root,
            server="http://x",
            cap=60,
            render=render,
            probe=lambda path: {"duration": 3.0, "frames": 72, "audio": False},
            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"),
            thresholds={"max_delta:slope:unknown": 0.5},
            regression_thresholds={"slope:delta_e76": -0.2},
            baseline_arm="base",
            gate_scope="all",
        )
        self.assertFalse(summary_bad["gates"]["passed"])
        for arm_name in ("base", "cand"):
            arm_gate = summary_bad["gates"]["arms"][arm_name]
            self.assertFalse(arm_gate["passed"])
            self.assertTrue(any("Unknown gate threshold key" in f for f in arm_gate["failures"]))
            self.assertTrue(any(">= 0" in f for f in arm_gate["failures"]))


class ResetAndLocalizedPopParityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h3c-reset-pop-bench-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def _build_orbit_reset_clips(h: int = 180, w: int = 320) -> tuple[list[np.ndarray], list[np.ndarray]]:
        """Synthetic delayed post-guide camera reset at after[1] (frame 0 pinned to before[-1])."""
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        before = []
        for i in range(14):
            shift = i * 2.2
            dark_scope = 42.0 + 28.0 * np.sin((xx + shift) / 14.0) + 18.0 * np.cos(yy / 18.0)
            rgb = np.stack([dark_scope * 0.9, dark_scope, dark_scope * 1.1], axis=-1)
            before.append(np.clip(rgb, 0, 255).astype(np.uint8))

        rng = np.random.default_rng(7)
        after_0 = np.clip(before[-1].astype(np.float32) + rng.uniform(-5.0, 5.0, before[-1].shape), 0, 255).astype(
            np.uint8
        )
        after = [after_0]
        for k in range(13):
            drift = k * 2.1
            arch = ((np.hypot(xx - w * 0.5, yy - h * 0.45) < min(h, w) * 0.34).astype(np.float32)) * 95.0
            frontal = 118.0 + arch + 26.0 * np.cos((xx - drift) / 15.0) + 15.0 * np.sin(yy / 16.0)
            rgb = np.stack([frontal * 1.05, frontal * 0.98, frontal * 0.88], axis=-1)
            after.append(np.clip(rgb, 0, 255).astype(np.uint8))
        return before, after

    @staticmethod
    def _build_localized_pop_clips(h: int = 360, w: int = 640) -> tuple[list[np.ndarray], list[np.ndarray], list[np.ndarray]]:
        """Synthetic clean camera pan and matching pan with a localized subject pop-in."""
        canvas_h, canvas_w = h + 80, w + 260
        rng = np.random.default_rng(19)
        yy, xx = np.mgrid[0:canvas_h, 0:canvas_w].astype(np.float32)
        wall_r = 105.0 + 35.0 * np.sin(xx / 55.0) + 22.0 * np.cos(yy / 42.0)
        wall_g = 98.0 + 30.0 * np.sin(xx / 55.0 + 0.4) + 25.0 * np.cos(yy / 48.0)
        wall_b = 92.0 + 28.0 * np.cos(xx / 62.0) + 20.0 * np.sin(yy / 36.0)
        pillars = ((xx.astype(np.int32) % 180) < 24).astype(np.float32) * (-38.0)
        fine = rng.normal(0.0, 4.0, (canvas_h, canvas_w, 1)).astype(np.float32)
        canvas = np.clip(np.stack([wall_r + pillars, wall_g + pillars, wall_b + pillars], axis=-1) + fine, 10, 245).astype(
            np.uint8
        )

        full_pan = [
            canvas[20 + i * 2 : 20 + i * 2 + h, 20 + i * 8 : 20 + i * 8 + w].copy()
            for i in range(28)
        ]
        before = full_pan[:14]
        after_clean = full_pan[14:]
        after_pop = [f.copy() for f in after_clean]
        for idx, frame in enumerate(after_pop):
            px0 = max(10, 430 - idx * 8)
            py0 = max(10, 140 - idx * 2)
            frame[py0 : py0 + 96, px0 : px0 + 64] = np.array([25, 30, 45], dtype=np.uint8)
        return before, after_clean, after_pop

    @staticmethod
    def _write_two_seg_sequence(
        folder: Path,
        name: str,
        seg1_frames: list[np.ndarray],
        seg2_frames: list[np.ndarray],
        fps: int = 24,
    ) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        entries = []
        for idx, frames in enumerate((seg1_frames, seg2_frames), start=1):
            st = store.stem(idx)
            vid = f"{st}.mp4"
            _write_rgb_mp4(folder / vid, frames, fps=fps)
            h, w, _ = frames[0].shape
            ctx = 0 if idx == 1 else 5
            entries.append({
                "index": idx,
                "stem": st,
                "frames": len(frames) + ctx,
                "played": len(frames),
                "context_frames": ctx,
                "carried_audio": False,
                "audio_sample_rate": None,
                "video": {"file": vid, "fps": fps, "frames": len(frames), "width": w, "height": h},
                "timeline": {"box": f"b{idx:03d}", "new_scene": idx == 1},
            })
        store.write_manifest(folder, {"version": 1, "name": name, "segments": entries, "takes": []})
        return folder

    def test_reconcile_helper_matches_video_join_and_falls_back_on_mixed_resolution(self):
        from h3_continuity import check_frames, seam_checks

        before, after = self._build_orbit_reset_clips(h=180, w=320)
        vj_ok = seam_checks.video_join(before, after, fps=24.0)
        self.assertEqual(vj_ok["status"], "ok")
        rec_ok = check_frames.reconcile_post_guide_reset(vj_ok, before, after, before_fps=24.0, after_fps=24.0)
        self.assertEqual(rec_ok["source"], "video_join")
        self.assertTrue(rec_ok["post_guide_reset"])
        self.assertEqual(rec_ok["post_reset_frame"], 1)
        self.assertGreater(rec_ok["post_seam_jump_ratio"], 8.0)

        before_2x = [f.repeat(2, axis=0).repeat(2, axis=1) for f in before]
        vj_unavail = seam_checks.video_join(before_2x, after, fps=24.0)
        self.assertEqual(vj_unavail["status"], "unavailable")
        rec_fb = check_frames.reconcile_post_guide_reset(vj_unavail, before_2x, after, before_fps=24.0, after_fps=24.0)
        self.assertEqual(rec_fb["source"], "check_frames")
        self.assertTrue(rec_fb["post_guide_reset"])
        self.assertEqual(rec_fb["post_reset_frame"], 1)
        self.assertGreater(rec_fb["post_seam_jump_ratio"], 8.0)
        self.assertFalse(rec_fb["localized_pop"])
        self.assertIsNone(rec_fb["localized_pop_ratio"])
        self.assertIsNone(rec_fb["pop_cell"])

    def test_evaluate_sequence_detects_matching_and_mixed_res_post_guide_reset_and_gates_fail_closed(self):
        before, after = self._build_orbit_reset_clips(h=180, w=320)
        before_2x = [f.repeat(2, axis=0).repeat(2, axis=1) for f in before]

        match_dir = self._write_two_seg_sequence(self.tmp / "reset_match", "reset-match", before, after)
        mixed_dir = self._write_two_seg_sequence(self.tmp / "reset_mixed", "reset-mixed", before_2x, after)

        rep_match = benchmark.evaluate_sequence(match_dir, every=4)
        self.assertIsNone(rep_match["segments"][0]["seam"]["post_guide_reset"])
        pgr_match = rep_match["segments"][1]["seam"]["post_guide_reset"]
        self.assertEqual(pgr_match["source"], "video_join")
        self.assertTrue(pgr_match["post_guide_reset"])
        self.assertEqual(rep_match["summary"]["post_guide_reset_count"], 1)
        self.assertGreater(rep_match["summary"]["max_post_seam_jump_ratio"], 8.0)

        rep_mixed = benchmark.evaluate_sequence(mixed_dir, every=4)
        self.assertEqual(rep_mixed["segments"][1]["seam"]["video_join"]["status"], "unavailable")
        pgr_mixed = rep_mixed["segments"][1]["seam"]["post_guide_reset"]
        self.assertEqual(pgr_mixed["source"], "check_frames")
        self.assertTrue(pgr_mixed["post_guide_reset"])
        self.assertEqual(rep_mixed["summary"]["post_guide_reset_count"], 1)
        self.assertGreater(rep_mixed["summary"]["max_post_seam_jump_ratio"], 8.0)
        self.assertIsNone(rep_mixed["summary"]["localized_pop_count"])
        self.assertIsNone(rep_mixed["summary"]["seam_flash_count"])
        self.assertIsNone(rep_mixed["summary"]["max_localized_pop_ratio"])

        # Absolute gates fail closed when reset count / jump ratio exceed limits
        g_fail = benchmark.evaluate_gates(
            rep_mixed,
            {"max_post_guide_resets": 0, "max_post_seam_jump_ratio": 3.0},
        )
        self.assertFalse(g_fail["passed"])
        self.assertEqual(len(g_fail["failures"]), 2)

        # Mixed-res has localized_pop_count, seam_flash_count, and max_localized_pop_ratio=None -> fail closed unless allow_missing=True
        mixed_unmeasured_gates = {
            "max_localized_pops": 0,
            "max_seam_flashes": 0,
            "max_localized_pop_ratio": 4.0,
        }
        g_missing = benchmark.evaluate_gates(rep_mixed, mixed_unmeasured_gates)
        self.assertFalse(g_missing["passed"])
        self.assertEqual(len(g_missing["failures"]), 3)
        g_allowed = benchmark.evaluate_gates(rep_mixed, mixed_unmeasured_gates, allow_missing=True)
        self.assertTrue(g_allowed["passed"])
        self.assertTrue(all(c.get("skipped") for c in g_allowed["checks"]))

        # CLI gate flags via measure_cli exit non-zero on reset failure
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = measure_cli.main([str(mixed_dir), "--max-post-guide-resets", "0"])
        self.assertEqual(rc, 1)

    def test_evaluate_sequence_detects_localized_pop_and_reports_deltas_and_regression_gates(self):
        before, after_clean, after_pop = self._build_localized_pop_clips(h=360, w=640)
        clean_dir = self._write_two_seg_sequence(self.tmp / "pan_clean", "pan-clean", before, after_clean)
        pop_dir = self._write_two_seg_sequence(self.tmp / "pan_pop", "pan-pop", before, after_pop)

        base_rep = benchmark.evaluate_sequence(clean_dir, every=4)
        cand_rep = benchmark.evaluate_sequence(pop_dir, every=4)

        self.assertEqual(base_rep["summary"]["localized_pop_count"], 0)
        self.assertEqual(cand_rep["summary"]["localized_pop_count"], 1)
        self.assertIsNotNone(cand_rep["summary"]["max_localized_pop_ratio"])
        self.assertGreater(cand_rep["summary"]["max_localized_pop_ratio"], 4.0)

        # Absolute and regression gates fail closed on localized pop regression
        g_abs = benchmark.evaluate_gates(
            cand_rep,
            {"max_localized_pops": 0, "max_localized_pop_ratio": 3.5},
        )
        self.assertFalse(g_abs["passed"])
        self.assertEqual(len(g_abs["failures"]), 2)

        g_reg = benchmark.evaluate_gates(
            cand_rep,
            None,
            baseline=base_rep,
            regression_thresholds={"max_localized_pops": 0.0, "max_localized_pop_ratio": 0.5},
        )
        self.assertFalse(g_reg["passed"])
        self.assertEqual(len(g_reg["failures"]), 2)

        # compare_reports, format_markdown, and format_arms_markdown include reset & pop metrics and deltas
        diff = benchmark.compare_reports(base_rep, cand_rep)
        for key in (
            "post_guide_reset_count",
            "max_post_seam_jump_ratio",
            "localized_pop_count",
            "max_localized_pop_ratio",
        ):
            self.assertIn(key, diff["summary_deltas"])
            self.assertIsNotNone(diff["summary_deltas"][key])
        self.assertEqual(diff["summary_deltas"]["localized_pop_count"], 1)
        self.assertGreater(diff["summary_deltas"]["max_localized_pop_ratio"], 1.0)

        md = benchmark.format_markdown(cand_rep, comparison=diff)
        self.assertIn("Post-Guide Resets / Localized Pops", md)
        self.assertIn("Max Post-Seam Jump Ratio", md)
        self.assertIn("Max Localized Pop Ratio", md)
        self.assertIn("| Localized Pops | +1 |", md)

        arms_md = benchmark.format_arms_markdown({"base": base_rep, "cand": cand_rep}, scenario="pop-check", baseline="base")
        self.assertIn("| Resets | Max Jump | Pops | Max Pop |", arms_md)
        self.assertIn("| Δ Resets | Δ Max Jump | Δ Pops | Δ Max Pop |", arms_md)

        # Empty segments default summary keys
        empty_summary = benchmark._summarize_segments([], {})
        self.assertEqual(empty_summary["segment_count"], 0)
        self.assertEqual(empty_summary["evaluated_seam_count"], 0)
        self.assertEqual(empty_summary["total_holds"], 0)
        for count_key in (
            "seam_freeze_count",
            "seam_flash_count",
            "stale_overlap_count",
            "seam_chroma_flag_count",
            "motion_speed_flag_count",
            "post_guide_reset_count",
            "localized_pop_count",
        ):
            self.assertIsNone(empty_summary[count_key], f"Expected empty summary {count_key} to be None")
        self.assertIsNone(empty_summary["max_post_seam_jump_ratio"])
        self.assertIsNone(empty_summary["max_localized_pop_ratio"])

    def test_unmeasured_seam_counts_fail_closed_in_relative_gates_and_render_dashes_in_markdown(self):
        def _seg(idx: int, *, joined: bool, seam: dict | None = None) -> dict:
            return {
                "segment": idx,
                "anchor_segment": 1,
                "joined": joined,
                "new_scene": False,
                "delta_e76": 0.0 if idx == 1 else 0.5,
                "lab": {"L": 50.0, "a": 0.0, "b": 0.0},
                "saturation": 0.2,
                "crush16": 0.0,
                "crackle": 0.001,
                "vignette": 0.01,
                "holds": [],
                "texture": [1.0],
                "texture_ratio": [1.0],
                "seam": seam or {},
            }

        # 1. Joined seam with unavailable checks -> all 7 counts are None.
        unmeasured_seg = _seg(
            2,
            joined=True,
            seam={
                "video_join": {"status": "unavailable", "reason": "mixed resolution"},
                "latent_overlap_mismatch": {"status": "unavailable", "reason": "absent"},
                "post_guide_reset": {
                    "source": "check_frames",
                    "post_guide_reset": False,
                    "post_seam_jump_ratio": 1.1,
                    "post_reset_frame": None,
                    "localized_pop": False,
                    "localized_pop_ratio": None,
                    "pop_cell": None,
                },
            },
        )
        unmeasured_summary = benchmark._summarize_segments([_seg(1, joined=False), unmeasured_seg], {})
        self.assertEqual(unmeasured_summary["evaluated_seam_count"], 1)
        self.assertEqual(unmeasured_summary["post_guide_reset_count"], 0)
        for key in (
            "seam_freeze_count",
            "seam_flash_count",
            "stale_overlap_count",
            "seam_chroma_flag_count",
            "motion_speed_flag_count",
            "localized_pop_count",
        ):
            self.assertIsNone(unmeasured_summary[key], f"Expected {key} to be None when unmeasured")

        # 2. post_guide_reset with source == "video_join" and finite localized_pop_ratio counts as measured.
        pgr_vj_seg = _seg(
            2,
            joined=True,
            seam={
                "post_guide_reset": {
                    "source": "video_join",
                    "post_guide_reset": False,
                    "post_seam_jump_ratio": 1.0,
                    "post_reset_frame": None,
                    "localized_pop": True,
                    "localized_pop_ratio": 5.2,
                    "pop_cell": [1, 2],
                },
            },
        )
        pgr_vj_summary = benchmark._summarize_segments([_seg(1, joined=False), pgr_vj_seg], {})
        self.assertEqual(pgr_vj_summary["localized_pop_count"], 1)
        self.assertEqual(pgr_vj_summary["post_guide_reset_count"], 0)

        # 3. Partial coverage across multiple joined seams aggregates over measured seams.
        measured_seg = _seg(
            3,
            joined=True,
            seam={
                "video_join": {
                    "status": "ok",
                    "seam_freeze": False,
                    "seam_flash": True,
                    "boundary_frame_mae": 1.5,
                    "post_guide_reset": False,
                    "post_seam_jump_ratio": 1.0,
                    "localized_pop": False,
                    "localized_pop_ratio": 1.2,
                },
                "seam_freeze": {"frozen": False},
                "adjacent_chroma_step": {"delta_ab": 0.5, "wb_shift": 0.01, "flagged": False},
                "motion_speed_ratio": {"ratio": 1.05, "flagged": True},
                "latent_overlap_mismatch": {"status": "ok", "stale": True, "overlap_mad": 0.05},
            },
        )
        partial_summary = benchmark._summarize_segments(
            [_seg(1, joined=False), unmeasured_seg, measured_seg],
            {},
        )
        self.assertEqual(partial_summary["evaluated_seam_count"], 2)
        self.assertEqual(partial_summary["seam_freeze_count"], 0)
        self.assertEqual(partial_summary["seam_flash_count"], 1)
        self.assertEqual(partial_summary["stale_overlap_count"], 1)
        self.assertEqual(partial_summary["seam_chroma_flag_count"], 0)
        self.assertEqual(partial_summary["motion_speed_flag_count"], 1)
        self.assertEqual(partial_summary["post_guide_reset_count"], 0)
        self.assertEqual(partial_summary["localized_pop_count"], 0)

        # 4. Baseline-relative delta and regression gates fail closed if either side has None.
        unmeasured_rep = {"name": "unmeasured", "summary": unmeasured_summary, "slopes": {}, "segments": []}
        measured_rep = {"name": "measured", "summary": partial_summary, "slopes": {}, "segments": []}

        for cand, base in ((unmeasured_rep, measured_rep), (measured_rep, unmeasured_rep)):
            g_delta_fail = benchmark.evaluate_gates(
                cand,
                {"max_delta:localized_pop_count": 0.0},
                baseline=base,
                regression_thresholds={"max_localized_pops": 0.0},
            )
            self.assertFalse(g_delta_fail["passed"])
            self.assertEqual(len(g_delta_fail["failures"]), 2)

            g_delta_skip = benchmark.evaluate_gates(
                cand,
                {"max_delta:localized_pop_count": 0.0},
                baseline=base,
                regression_thresholds={"max_localized_pops": 0.0},
                allow_missing=True,
            )
            self.assertTrue(g_delta_skip["passed"])
            self.assertTrue(all(c.get("skipped") for c in g_delta_skip["checks"]))

        # 5. format_markdown and format_arms_markdown render None counts as "—" (not "None" or "0").
        md = benchmark.format_markdown(unmeasured_rep)
        self.assertIn("| Seam Freezes / Flashes | — / — |", md)
        self.assertIn("| Post-Guide Resets / Localized Pops | 0 / — |", md)
        self.assertNotIn("None", md)

        arms_md = benchmark.format_arms_markdown(
            {"base": measured_rep, "cand": unmeasured_rep},
            scenario="unmeasured-check",
            baseline="base",
        )
        self.assertIn("| `cand` |", arms_md)
        cand_row = next(line for line in arms_md.splitlines() if line.startswith("| `cand` |"))
        self.assertIn("| 0 | — | 0 | 1.100 | — | — | — |", cand_row)
        self.assertNotIn("None", arms_md)


if __name__ == "__main__":
    unittest.main()
