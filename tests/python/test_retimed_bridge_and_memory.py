"""Behavioral tests for retimed/reversed edit-bridge audio pinning and visual memory mapping/loading."""
import json
import os
import tempfile
import unittest
from unittest import mock

import av
import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import stacks, store, timeline as rules, timeline_node, timing, visual_memory  # noqa: E402

from .helpers import box, parse  # noqa: E402


def _write_ramp_mp4(path: str, frame_count: int, width: int = 32, height: int = 32, fps: int = 24) -> list[int]:
    """Write an SDR H.264 MP4 where frame `i` has a distinct uniform luma level `val[i]` in `[20, 235]`."""
    levels = [int(round(20 + (215 * i) / max(1, frame_count - 1))) for i in range(frame_count)]
    with av.open(path, mode="w") as container:
        stream = container.add_stream("libx264", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": "0", "preset": "ultrafast"}
        for lvl in levels:
            rgb = np.full((height, width, 3), lvl, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode(None):
            container.mux(pkt)
    return levels


def _make_entry(
    index: int,
    box_id: str,
    frames: int,
    *,
    context: int = 0,
    played: int | None = None,
    width: int = 32,
    height: int = 32,
    video: dict | None = None,
    created: str | None = None,
    audio_sample_rate: int | None = None,
) -> dict:
    entry = {
        "index": index,
        "stem": store.stem(index),
        "frames": frames,
        "context_frames": context,
        "latent_width": width,
        "latent_height": height,
        "created": created or f"2026-12-20T10:00:0{index}",
        "timeline": {"box": box_id, "layout": f"layout_{index}"},
    }
    if played is not None:
        entry["played"] = played
    if video is not None:
        entry["video"] = video
    if audio_sample_rate is not None:
        entry["audio_sample_rate"] = audio_sample_rate
    return entry


class _OrderRecordingVAE:
    """Deterministic fake VAE that records encoded pixel frame means in channel 0 and decodes them back."""

    def __init__(self):
        self.encoded_batches: list[torch.Tensor] = []

    def encode(self, pixels: torch.Tensor) -> torch.Tensor:
        self.encoded_batches.append(pixels.detach().clone())
        n_frames = int(pixels.shape[0])
        tokens = timing.tokens_for_frames(n_frames)
        h_lat = max(1, int(pixels.shape[1]) // 16)
        w_lat = max(1, int(pixels.shape[2]) // 16)
        lat = torch.zeros((1, 24, tokens, h_lat, w_lat), dtype=torch.float32)
        # Store first-frame and last-frame mean intensity in channels 0 and 1 so callers can inspect ordering.
        lat[:, 0, :, :, :] = float(pixels[0].mean())
        lat[:, 1, :, :, :] = float(pixels[-1].mean())
        for t in range(tokens):
            f_idx = min(n_frames - 1, int(round(t * (n_frames - 1) / max(1, tokens - 1))))
            lat[:, 2, t, :, :] = float(pixels[f_idx].mean())
        return lat

    def decode(self, latents: torch.Tensor) -> torch.Tensor:
        tokens = int(latents.shape[2])
        n_frames = timing.frames_for_tokens(tokens)
        h = int(latents.shape[3]) * 16
        w = int(latents.shape[4]) * 16
        # Decode a linear ramp keyed by channel 2 of the latent tokens.
        out = torch.zeros((n_frames, h, w, 3), dtype=torch.float32)
        for i in range(n_frames):
            t_idx = min(tokens - 1, i * tokens // max(1, n_frames))
            out[i] = float(latents[0, 2, t_idx, 0, 0])
        return out


class RetimedBridgeAudioPinTest(unittest.TestCase):
    """Tests for _resolve_edit_audio_pin on slowed, sped-up, reversed, varispeed, and audio_source_take clips."""

    def _make_two_clip_folder(self, folder: str, sr: int = 8000, frames: int = 56):
        n_samples = timing.sample_at_frame(frames, sr)
        t = torch.arange(n_samples, dtype=torch.float32) / float(sr)
        # Clip A: first half = 0.20 DC + 220Hz tone, second half = 0.60 DC + 440Hz tone
        half = n_samples // 2
        wave_a = torch.zeros((2, n_samples), dtype=torch.float32)
        wave_a[:, :half] = 0.20 + 0.05 * torch.sin(2.0 * np.pi * 220.0 * t[:half])
        wave_a[:, half:] = 0.60 + 0.05 * torch.sin(2.0 * np.pi * 440.0 * t[half:])

        # Clip B: first half = -0.25, second half = -0.70
        wave_b = torch.zeros((2, n_samples), dtype=torch.float32)
        wave_b[:, :half] = -0.25 + 0.05 * torch.sin(2.0 * np.pi * 330.0 * t[:half])
        wave_b[:, half:] = -0.70 + 0.05 * torch.sin(2.0 * np.pi * 550.0 * t[half:])

        seg_a = {
            "index": 1, "stem": "a", "frames": frames, "context_frames": 0, "played": frames,
            "audio_sample_rate": sr, "created": "2026-12-20T10:00:01", "timeline": {"box": "a"},
        }
        seg_b = {
            "index": 2, "stem": "b", "frames": frames, "context_frames": 0, "played": frames,
            "audio_sample_rate": sr, "created": "2026-12-20T10:00:02", "timeline": {"box": "b"},
        }
        store.save_segment(folder, seg_a, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1), wave_a)
        store.save_segment(folder, seg_b, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1), wave_b)
        return seg_a, seg_b, {"segments": [seg_a, seg_b], "bridges": []}

    def test_slowed_0_5x_clip_returns_non_silent_aligned_audio_without_stack_build(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            _, _, manifest = self._make_two_clip_folder(folder, sr=sr, frames=56)
            br_dict = {"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 1,
                       "prompt": "Pan.", "audio_mode": "keep_original"}
            tl = parse(
                [
                    box("a", 56, prompt="She says <d>Hold on.</d>", speed=0.5),
                    box("b", 56, cut=True),
                ],
                requires=["join-bridges-1", "clip-edits-1"],
                bridges=[br_dict],
            )
            # Slowed 0.5x clip A plays 112 visible frames (raw waveform only has 56 frames).
            self.assertEqual(rules.visible_frames(tl, 0), 112)
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not rebuild video stack")):
                pin, digest = timeline_node._resolve_edit_audio_pin(
                    folder, tl, manifest, tl.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
            self.assertIsNotNone(pin)
            self.assertIsNone(digest)
            wave = pin["waveform"][0]
            self.assertEqual(wave.shape[1], timing.sample_at_frame(39, sr))
            # Leading 18 frames come from the tail of slowed clip A (which was +0.60, NOT silence 0.0!).
            a_slice = wave[:, :timing.sample_at_frame(14, sr)]
            b_slice = wave[:, timing.sample_at_frame(24, sr):timing.sample_at_frame(36, sr)]
            self.assertGreater(float(a_slice.abs().mean()), 0.30, "slowed clip A tail must not be silent")
            self.assertAlmostEqual(float(b_slice.mean()), -0.25, delta=0.06)

    def test_sped_up_2x_clip_returns_aligned_audio(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            _, _, manifest = self._make_two_clip_folder(folder, sr=sr, frames=56)
            br_dict = {"before": "b", "mode": "edit", "left": 10, "right": 10, "seed": 1,
                       "prompt": "Pan.", "audio_mode": "keep_original"}
            tl = parse(
                [
                    box("a", 56, prompt="She says <d>Quick!</d>", speed=2.0),
                    box("b", 56, cut=True, speed=2.0),
                ],
                requires=["join-bridges-1", "clip-edits-1"],
                bridges=[br_dict],
            )
            self.assertEqual(rules.visible_frames(tl, 0), 28)
            self.assertEqual(rules.visible_frames(tl, 1), 28)
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not rebuild video stack")):
                pin, _ = timeline_node._resolve_edit_audio_pin(
                    folder, tl, manifest, tl.bridges[0], 0, 1, 22, {}, pin_target_audio=False
                )
            self.assertIsNotNone(pin)
            wave = pin["waveform"][0]
            self.assertEqual(wave.shape[1], timing.sample_at_frame(22, sr))
            a_slice = wave[:, :timing.sample_at_frame(8, sr)]
            b_slice = wave[:, timing.sample_at_frame(14, sr):timing.sample_at_frame(20, sr)]
            self.assertGreater(float(a_slice.mean()), 0.35)
            self.assertLess(float(b_slice.mean()), -0.15)

    def test_reversed_clips_pin_reversed_cut_boundaries(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            _, _, manifest = self._make_two_clip_folder(folder, sr=sr, frames=56)
            br_dict = {"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 1,
                       "prompt": "Pan.", "audio_mode": "keep_original"}
            tl = parse(
                [
                    box("a", 56, prompt="She says <d>Rewind.</d>", reverse=True),
                    box("b", 56, cut=True, reverse=True),
                ],
                requires=["join-bridges-1", "clip-edits-1"],
                bridges=[br_dict],
            )
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not rebuild video stack")):
                pin, _ = timeline_node._resolve_edit_audio_pin(
                    folder, tl, manifest, tl.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
            self.assertIsNotNone(pin)
            wave = pin["waveform"][0]
            # Reversed clip A's visible tail is its original FIRST half (~+0.20, not +0.60).
            # Reversed clip B's visible head is its original SECOND half (~-0.70, not -0.25).
            a_slice = wave[:, :timing.sample_at_frame(14, sr)]
            b_slice = wave[:, timing.sample_at_frame(24, sr):timing.sample_at_frame(36, sr)]
            self.assertAlmostEqual(float(a_slice.mean()), 0.20, delta=0.06)
            self.assertAlmostEqual(float(b_slice.mean()), -0.70, delta=0.06)

    def test_audio_source_take_override_is_pinned(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            _, _, manifest = self._make_two_clip_folder(folder, sr=sr, frames=56)
            # Save an alternate take in takes/t001/ with distinct +0.85 amplitude.
            takes_dir = os.path.join(folder, "takes", "t001")
            os.makedirs(takes_dir, exist_ok=True)
            alt_created = "2026-12-20T09:59:59"
            alt_entry = {
                "index": 1, "stem": "alt_a", "frames": 56, "context_frames": 0, "played": 56,
                "audio_sample_rate": sr, "created": alt_created, "timeline": {"box": "a"},
            }
            store.save_segment(
                takes_dir, alt_entry, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                torch.full((2, timing.sample_at_frame(56, sr)), 0.85),
            )
            br_dict = {"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 1,
                       "prompt": "Pan.", "audio_mode": "keep_original"}
            tl = parse(
                [
                    box("a", 56, prompt="She says <d>Alt take.</d>", audio_source_take=alt_created),
                    box("b", 56, cut=True),
                ],
                requires=["join-bridges-1", "clip-edits-1"],
                bridges=[br_dict],
            )
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not rebuild video stack")):
                pin, _ = timeline_node._resolve_edit_audio_pin(
                    folder, tl, manifest, tl.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
            self.assertIsNotNone(pin)
            wave = pin["waveform"][0]
            a_slice = wave[:, :timing.sample_at_frame(14, sr)]
            self.assertAlmostEqual(float(a_slice.mean()), 0.85, delta=0.05)

    def test_audio_pitch_preserve_false_routes_through_sound(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            _, _, manifest = self._make_two_clip_folder(folder, sr=sr, frames=56)
            br_dict = {"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 1,
                       "prompt": "Pan.", "audio_mode": "keep_original"}
            tl = parse(
                [
                    box("a", 56, prompt="She says <d>Varispeed.</d>", speed=0.5, audio_pitch_preserve=False),
                    box("b", 56, cut=True),
                ],
                requires=["join-bridges-1", "clip-edits-1"],
                bridges=[br_dict],
            )
            with mock.patch.object(stacks, "_sound", wraps=stacks._sound) as spy_sound:
                pin, _ = timeline_node._resolve_edit_audio_pin(
                    folder, tl, manifest, tl.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
            self.assertIsNotNone(pin)
            self.assertEqual(spy_sound.call_count, 1)
            self.assertIs(spy_sound.call_args.kwargs["pitch_preserve"], False)

    def test_unretimed_clip_preserves_fast_path_without_calling_sound_or_stack(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            _, _, manifest = self._make_two_clip_folder(folder, sr=sr, frames=56)
            br_dict = {"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 1,
                       "prompt": "Pan.", "audio_mode": "keep_original"}
            tl = parse(
                [box("a", 56, prompt="She says <d>Normal.</d>"), box("b", 56, cut=True)],
                requires=["join-bridges-1"],
                bridges=[br_dict],
            )
            with mock.patch.object(stacks, "_sound", side_effect=AssertionError("unretimed must skip _sound")), \
                 mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("unretimed must skip stack")):
                pin, _ = timeline_node._resolve_edit_audio_pin(
                    folder, tl, manifest, tl.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
            self.assertIsNotNone(pin)
            wave = pin["waveform"][0]
            self.assertAlmostEqual(float(wave[:, :timing.sample_at_frame(14, sr)].mean()), 0.60, delta=0.06)
            self.assertAlmostEqual(float(wave[:, timing.sample_at_frame(24, sr):timing.sample_at_frame(36, sr)].mean()), -0.25, delta=0.06)


class VisualMemoryRetimingRecordsTest(unittest.TestCase):
    """Tests for visual_memory.records() on reversed, slowed, sped-up, and unretimed clips."""

    def test_reversed_whole_replay_and_scene_tail_select_trim_start(self):
        tl_whole = parse(
            [
                box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=15, trim_out=105),
                box("b2", 90, prompt="Next shot.", cut=True, new_scene=False, memory="scene"),
            ],
            requires=["clip-edits-1"],
        )
        entries = {1: _make_entry(1, "b1", 124)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs = visual_memory.records(tl_whole, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(len(recs), 1)
        rec = recs[0]
        self.assertTrue(rec["whole"])
        self.assertEqual(rec["frame"], 15)  # own_lo = context(0) + trim_in(15)
        self.assertEqual(rec["frames"], visual_memory.MAX_REPLAY_FRAMES)
        self.assertEqual(rec["speed"], 1.0)
        self.assertIs(rec["reverse"], True)
        self.assertEqual(rec["trim_in"], 15)
        self.assertEqual(rec["trim_end"], 105)

        # scene_tail on reversed clip selects trim_in (visible end of reversed clip)
        tl_tail = parse(
            [
                box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=15, trim_out=105),
                box("b2", 90, prompt="Close-up.", cut=True, new_scene=False, memory="scene_tail"),
            ],
            requires=["clip-edits-1"],
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            tail_recs = visual_memory.records(tl_tail, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(len(tail_recs), 1)
        self.assertFalse(tail_recs[0].get("whole", False))
        self.assertEqual(tail_recs[0]["frame"], 15)
        self.assertIs(tail_recs[0]["reverse"], True)

    def test_slowed_and_sped_up_mid_clip_moments_map_into_trimmed_range(self):
        entries = {1: _make_entry(1, "b1", 124)}

        # Slowed 0.5x: trim [10, 110) -> 100 trimmed frames -> 200 visible frames.
        # Visible frame 60 -> 60 * 0.5 = 30 -> source frame 10 + 30 = 40.
        tl_slow = parse(
            [
                box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off",
                    speed=0.5, trim_in=10, trim_out=110),
                box("b2", 90, prompt="Street.", cut=True, new_scene=True, memory="selected",
                    memories=[{"box": "b1", "frame": 60, "label": "mid slow"}]),
            ],
            requires=["clip-edits-1"],
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            slow_recs = visual_memory.records(tl_slow, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(slow_recs[0]["frame"], 40)
        self.assertEqual(slow_recs[0]["speed"], 0.5)
        self.assertIs(slow_recs[0]["reverse"], False)
        self.assertEqual(slow_recs[0]["trim_in"], 10)
        self.assertEqual(slow_recs[0]["trim_end"], 110)

        # Sped-up 2.0x: trim [10, 110) -> 100 trimmed frames -> 50 visible frames.
        # Visible frame 20 -> 20 * 2.0 = 40 -> source frame 10 + 40 = 50.
        tl_fast = parse(
            [
                box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off",
                    speed=2.0, trim_in=10, trim_out=110),
                box("b2", 90, prompt="Street.", cut=True, new_scene=True, memory="selected",
                    memories=[{"box": "b1", "frame": 20, "label": "mid fast"}]),
            ],
            requires=["clip-edits-1"],
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            fast_recs = visual_memory.records(tl_fast, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(fast_recs[0]["frame"], 50)
        self.assertEqual(fast_recs[0]["speed"], 2.0)

    def test_unretimed_record_omits_retiming_metadata(self):
        tl = parse([
            box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off"),
            box("b2", 90, prompt="Close-up.", cut=True, new_scene=False, memory="scene_tail"),
        ])
        entries = {1: _make_entry(1, "b1", 124)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs = visual_memory.records(tl, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(recs[0]["frame"], 119)
        for key in ("speed", "reverse", "trim_in", "trim_end"):
            self.assertNotIn(key, recs[0])

    def test_v310_outgoing_and_cast_tail_labels_map_to_true_tail_on_retimed_clips(self):
        # Continuation emits v3.1.0 "outgoing state of the current scene" with frame = played - 5.
        tl_slow_cont = parse(
            [
                box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", speed=0.5),
                box("b2", 68, prompt="Continue.", cut=False, memory="scene"),
            ],
            requires=["clip-edits-1"],
        )
        entries = {1: _make_entry(1, "b1", 90)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_slow = visual_memory.records(tl_slow_cont, 1, "", entries, lambda _i, _e: True)
        outgoing = next(r for r in recs_slow if r["label"] == "outgoing state of the current scene")
        # span(5, 0.5) = 3 -> upper = 90 - 3 = 87 (not mid-clip 43!).
        self.assertEqual(outgoing["frame"], 87)

        tl_rev_cont = parse(
            [
                box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=12, trim_out=82),
                box("b2", 68, prompt="Continue.", cut=False, memory="scene"),
            ],
            requires=["clip-edits-1"],
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_rev = visual_memory.records(tl_rev_cont, 1, "", entries, lambda _i, _e: True)
        outgoing_rev = next(r for r in recs_rev if r["label"] == "outgoing state of the current scene")
        self.assertEqual(outgoing_rev["frame"], 12)  # trim_in (visible end of reversed clip)

        # Cast memory _near_end ("showing <Subject 1>") on slowed & reversed clip maps to trim_in.
        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Kira", "pictures": [], "description": "Coat.", "looks": []},
                {"id": "e2", "kind": "place", "name": "Hall", "pictures": [], "description": "Marble.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rain.", "looks": []},
            ]
        }
        tl_cast = parse(
            [
                box("b1", 90, prompt="Kira in hall.", cut=True, new_scene=True, memory="off",
                    speed=0.5, reverse=True, trim_in=10, trim_out=80,
                    schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
                box("b2", 68, prompt="Kira on street.", cut=True, new_scene=True, memory="cast",
                    schedule={"entities": ["e1"], "place": "e3"}, cast={"<Subject 1>": "e1"}),
            ],
            requires=["clip-edits-1"],
            bible=bible,
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            cast_recs = visual_memory.records(tl_cast, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(len(cast_recs), 1)
        self.assertEqual(cast_recs[0]["label"], "showing <Subject 1>")
        self.assertEqual(cast_recs[0]["frame"], 10)  # trim_in

    def test_speed_0_25_and_4_0_boundary_clamping_hits_exact_end_frames(self):
        entries = {1: _make_entry(1, "b1", 90)}
        # 0.25x forward tail over [0, 90): span = floor(4*0.25)+1 = 2 -> start=88, indices=[88,88,88,88,89]
        tl_q_fwd = parse(
            [
                box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", speed=0.25),
                box("b2", 68, prompt="Next.", cut=True, new_scene=False, memory="scene_tail"),
            ],
            requires=["clip-edits-1"],
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_q_fwd = visual_memory.records(tl_q_fwd, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(recs_q_fwd[0]["frame"], 88)
        with mock.patch.object(store, "has_segment_latents", return_value=True):
            idx_q_fwd, _ = visual_memory._retimed_frame_indices(recs_q_fwd[0], entries[1], "", 5)
        self.assertEqual(idx_q_fwd, [88, 88, 88, 88, 89])

        # 0.25x reversed head (frame=0): start=88, indices=[89,88,88,88,88]
        tl_q_rev = parse(
            [
                box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", speed=0.25, reverse=True),
                box("b2", 68, prompt="Next.", cut=True, new_scene=True, memory="selected",
                    memories=[{"box": "b1", "frame": 0, "label": "rev head"}]),
            ],
            requires=["clip-edits-1"],
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_q_rev = visual_memory.records(tl_q_rev, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(recs_q_rev[0]["frame"], 88)
        with mock.patch.object(store, "has_segment_latents", return_value=True):
            idx_q_rev, _ = visual_memory._retimed_frame_indices(recs_q_rev[0], entries[1], "", 5)
        self.assertEqual(idx_q_rev, [89, 88, 88, 88, 88])

        # 4.0x forward tail over [0, 90): span = floor(4*4.0)+1 = 17 -> start=73, indices=[73,77,81,85,89]
        tl_4_fwd = parse(
            [
                box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", speed=4.0),
                box("b2", 68, prompt="Next.", cut=True, new_scene=False, memory="scene_tail"),
            ],
            requires=["clip-edits-1"],
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_4_fwd = visual_memory.records(tl_4_fwd, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(recs_4_fwd[0]["frame"], 73)
        with mock.patch.object(store, "has_segment_latents", return_value=True):
            idx_4_fwd, _ = visual_memory._retimed_frame_indices(recs_4_fwd[0], entries[1], "", 5)
        self.assertEqual(idx_4_fwd, [73, 77, 81, 85, 89])

    def test_selected_bounds_and_layer_selection_use_retimed_coordinates(self):
        # 0.5x over 90 source frames -> 180 visible frames: frame 150 must be accepted and map to source 75.
        tl_slow_sel = parse(
            [
                box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", speed=0.5),
                box("b2", 68, prompt="Street.", cut=True, new_scene=True, memory="selected",
                    memories=[{"box": "b1", "frame": 150, "label": "late slow"}]),
            ],
            requires=["clip-edits-1"],
        )
        entries = {1: _make_entry(1, "b1", 90)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs = visual_memory.records(tl_slow_sel, 1, "", entries, lambda _i, _e: True)
        self.assertEqual(recs[0]["frame"], 75)

        # 2.0x over 90 source frames -> 45 visible frames: frame 60 must be rejected during parse/memory_sources.
        with self.assertRaisesRegex(ValueError, "plays 45 frames"):
            parse(
                [
                    box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", speed=2.0),
                    box("b2", 68, prompt="Street.", cut=True, new_scene=True, memory="selected",
                        memories=[{"box": "b1", "frame": 60, "label": "past visible end"}]),
                ],
                requires=["clip-edits-1"],
            )

        # Reversed stacked clip: layer switches from main "b1" to "b1_alt" at source frame 40.
        # For whole-clip replay of reversed b1 (trim [10, 80)), visible closing frame is trim_in=10 -> main "b1" (not "b1_alt").
        tl_rev_layer = parse(
            [
                box(
                    "b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=10, trim_out=80,
                    layers=[{"id": "b1_alt", "prompt": "Alt angle."}],
                    switch={"fade": 0, "cuts": [{"at": 40, "to": "b1_alt"}]},
                ),
                box("b2", 68, prompt="Next.", cut=True, new_scene=False, memory="scene"),
            ],
            requires=["clip-edits-1", "video-layers-1"],
        )
        layer_entries = {
            "b1_alt": {
                "index": 1, "stem": "layer@b1_alt", "frames": 90, "context_frames": 0,
                "latent_width": 32, "latent_height": 32, "created": "2026-12-20T10:00:09",
                "timeline": {"box": "b1", "layer": "b1_alt", "layout": "layout_alt"},
            }
        }
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            rev_layer_recs = visual_memory.records(
                tl_rev_layer, 1, "", entries, lambda _i, _e: True, layer_entries=layer_entries
            )
        self.assertEqual(len(rev_layer_recs), 1)
        self.assertNotIn("layer", rev_layer_recs[0])  # main video "b1" is on screen at trim_in=10


class VisualMemoryRetimedLoadingTest(unittest.TestCase):
    """Tests for visual_memory.load() and visual_memory.load_pixels() visible-playback ordering."""

    def test_load_and_load_pixels_return_visible_order_for_reversed_mp4_segment(self):
        with tempfile.TemporaryDirectory() as folder:
            mp4_name = "s001.mp4"
            levels = _write_ramp_mp4(os.path.join(folder, mp4_name), frame_count=90, width=32, height=32, fps=24)
            entry = _make_entry(
                1, "b1", 90, context=0, played=90, width=32, height=32,
                video={"file": mp4_name, "fps": 24, "width": 32, "height": 32, "frames": 90, "color_space": "sRGB"},
            )
            store.save_segment(
                folder, entry,
                torch.zeros(1, 24, timing.tokens_for_frames(90), 2, 2),
                torch.zeros(1, 32, 2, 10),
                None,
            )
            tl = parse(
                [
                    box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off",
                        reverse=True, trim_in=10, trim_out=80),
                    box("b2", 68, prompt="Next.", cut=True, new_scene=False, memory="scene"),
                ],
                requires=["clip-edits-1"],
            )
            entries = {1: entry}
            recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, width=32, height=32)
            self.assertEqual(len(recs), 1)
            self.assertTrue(recs[0]["whole"])
            self.assertEqual(recs[0]["frame"], 10)

            # load_pixels(): for 22-frame reversed replay starting at trim_in=10, visible order is [31 .. 10].
            # sample_memory_indices(22, True) = [0, 21] -> raw frames [31, 10] (brighter first, darker last!).
            pixels = visual_memory.load_pixels(folder, entries, recs)
            self.assertEqual(len(pixels), 1)
            self.assertIsNotNone(pixels[0])
            sampled, timestamps = pixels[0]
            self.assertEqual(sampled.shape[0], 2)
            self.assertEqual(timestamps, [0.0, 21 / timing.FPS])
            first_luma = float(sampled[0].mean()) * 255.0
            last_luma = float(sampled[1].mean()) * 255.0
            self.assertAlmostEqual(first_luma, levels[31], delta=4.0)
            self.assertAlmostEqual(last_luma, levels[10], delta=4.0)
            self.assertGreater(first_luma, last_luma)

            # load(): re-encodes visible-order pixels [31, 30, ..., 10] via vae.encode (never reverses raw latents).
            vae = _OrderRecordingVAE()
            windows = visual_memory.load(folder, entries, recs, vae=vae, width=32, height=32)
            self.assertEqual(len(windows), 1)
            self.assertEqual(windows[0].shape, (1, 24, recs[0]["tokens"], 2, 2))
            self.assertEqual(len(vae.encoded_batches), 1)
            enc_pixels = vae.encoded_batches[0]
            self.assertEqual(enc_pixels.shape[0], 22)
            self.assertAlmostEqual(float(enc_pixels[0].mean()) * 255.0, levels[31], delta=4.0)
            self.assertAlmostEqual(float(enc_pixels[-1].mean()) * 255.0, levels[10], delta=4.0)
            # Strictly decreasing brightness across the reversed 22-frame window.
            frame_means = [float(enc_pixels[i].mean()) for i in range(22)]
            self.assertEqual(frame_means, sorted(frame_means, reverse=True))

    def test_load_and_load_pixels_retimed_speed_2x_preserves_stepped_order(self):
        with tempfile.TemporaryDirectory() as folder:
            mp4_name = "s001.mp4"
            levels = _write_ramp_mp4(os.path.join(folder, mp4_name), frame_count=90, width=32, height=32, fps=24)
            entry = _make_entry(
                1, "b1", 90, context=0, played=90, width=32, height=32,
                video={"file": mp4_name, "fps": 24, "width": 32, "height": 32, "frames": 90, "color_space": "sRGB"},
            )
            store.save_segment(
                folder, entry,
                torch.zeros(1, 24, timing.tokens_for_frames(90), 2, 2),
                torch.zeros(1, 32, 2, 10),
                None,
            )
            tl = parse(
                [
                    box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", speed=2.0),
                    box("b2", 68, prompt="Street.", cut=True, new_scene=True, memory="selected",
                        memories=[{"box": "b1", "frame": 10, "label": "sped mid"}]),
                ],
                requires=["clip-edits-1"],
            )
            entries = {1: entry}
            recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, width=32, height=32)
            # Visible frame 10 at 2.0x -> source frame 20; 5 visible frames sample [20, 22, 24, 26, 28].
            self.assertEqual(recs[0]["frame"], 20)

            vae = _OrderRecordingVAE()
            windows = visual_memory.load(folder, entries, recs, vae=vae, width=32, height=32)
            self.assertEqual(windows[0].shape, (1, 24, 2, 2, 2))
            enc_pixels = vae.encoded_batches[0]
            self.assertEqual(enc_pixels.shape[0], 5)
            for k, expected_src in enumerate((20, 22, 24, 26, 28)):
                self.assertAlmostEqual(float(enc_pixels[k].mean()) * 255.0, levels[expected_src], delta=4.0)

    def test_load_reversed_latent_only_segment_decodes_reorders_pixels_and_reencodes(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = _make_entry(1, "b1", 90, context=0, played=90, width=32, height=32)
            total_tok = timing.tokens_for_frames(90)
            raw_lat = torch.zeros((1, 24, total_tok, 2, 2), dtype=torch.float32)
            for t in range(total_tok):
                raw_lat[:, 2, t, :, :] = (t + 1) / float(total_tok)
            store.save_segment(folder, entry, raw_lat, torch.zeros(1, 32, 2, 10), None)

            tl = parse(
                [
                    box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", reverse=True),
                    box("b2", 68, prompt="Next.", cut=True, new_scene=False, memory="scene"),
                ],
                requires=["clip-edits-1"],
            )
            entries = {1: entry}
            recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, width=32, height=32)
            vae = _OrderRecordingVAE()
            windows = visual_memory.load(folder, entries, recs, vae=vae, width=32, height=32)
            self.assertEqual(windows[0].shape, (1, 24, recs[0]["tokens"], 2, 2))
            # Verify it decoded pixels, reversed in pixel space, and re-encoded via vae.encode.
            self.assertEqual(len(vae.encoded_batches), 1)
            enc = vae.encoded_batches[0]
            self.assertGreater(float(enc[0].mean()), float(enc[-1].mean()))

    def test_load_retimed_raises_when_vae_is_none(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = _make_entry(1, "b1", 90, context=0, played=90, width=32, height=32)
            total_tok = timing.tokens_for_frames(90)
            store.save_segment(
                folder, entry,
                torch.zeros(1, 24, total_tok, 2, 2),
                torch.zeros(1, 32, 2, 10),
                None,
            )
            tl = parse(
                [
                    box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", reverse=True),
                    box("b2", 68, prompt="Next.", cut=True, new_scene=False, memory="scene"),
                ],
                requires=["clip-edits-1"],
            )
            entries = {1: entry}
            recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, width=32, height=32)
            with mock.patch.object(store, "load_video_window", side_effect=AssertionError("must not fall back")):
                with self.assertRaisesRegex(ValueError, "connect vae to load retimed visual memory from box 1"):
                    visual_memory.load(folder, entries, recs, vae=None, width=32, height=32)

    def test_load_retimed_prefers_clean_latents_over_post_processed_or_hdr_mp4(self):
        with tempfile.TemporaryDirectory() as folder:
            mp4_name = "s001.mp4"
            _write_ramp_mp4(os.path.join(folder, mp4_name), frame_count=90, width=32, height=32, fps=24)
            total_tok = timing.tokens_for_frames(90)
            raw_lat = torch.zeros((1, 24, total_tok, 2, 2), dtype=torch.float32)
            for t in range(total_tok):
                raw_lat[:, 2, t, :, :] = (t + 1) / float(total_tok)

            for case_name, video_meta in (
                (
                    "post_processed",
                    {"file": mp4_name, "fps": 48, "width": 32, "height": 32, "frames": 90,
                     "color_space": "sRGB"},
                ),
                (
                    "hdr",
                    {"file": mp4_name, "fps": 24, "width": 32, "height": 32, "frames": 90,
                     "color_space": "HDR PQ"},
                ),
            ):
                with self.subTest(case=case_name):
                    entry = _make_entry(1, "b1", 90, context=0, played=90, width=32, height=32, video=video_meta)
                    store.save_segment(folder, entry, raw_lat, torch.zeros(1, 32, 2, 10), None)
                    tl = parse(
                        [
                            box("b1", 90, prompt="Hall.", cut=True, new_scene=True, memory="off", reverse=True),
                            box("b2", 68, prompt="Next.", cut=True, new_scene=False, memory="scene"),
                        ],
                        requires=["clip-edits-1"],
                    )
                    entries = {1: entry}
                    recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, width=32, height=32)
                    vae = _OrderRecordingVAE()
                    with mock.patch.object(
                        visual_memory, "_load_retimed_video_frames",
                        side_effect=AssertionError(f"must prefer clean latents over {case_name} MP4"),
                    ):
                        windows = visual_memory.load(folder, entries, recs, vae=vae, width=32, height=32)
                    self.assertEqual(windows[0].shape, (1, 24, recs[0]["tokens"], 2, 2))
                    self.assertGreater(float(vae.encoded_batches[0][0].mean()), float(vae.encoded_batches[0][-1].mean()))

    def test_load_pixels_retimed_latentless_continuing_clip_handles_context_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            mp4_name = "s002.mp4"
            # Native continuing clip with context_frames=22 and 68 played frames (90 total), latents absent on disk.
            levels = _write_ramp_mp4(os.path.join(folder, mp4_name), frame_count=68, width=32, height=32, fps=24)
            entry = _make_entry(
                2, "b2", 90, context=22, played=68, width=32, height=32,
                video={"file": mp4_name, "fps": 24, "width": 32, "height": 32, "frames": 68, "color_space": "sRGB"},
            )
            entries = {2: entry}
            # Latent-less continuing clip record stores clip-local start frame (trim_in=5), not context+5.
            recs = [{
                "box": "b2",
                "index": 2,
                "frame": 5,
                "tokens": 7,
                "frames": 22,
                "whole": True,
                "label": "the previous shot before this cut",
                "speed": 1.0,
                "reverse": True,
                "trim_in": 5,
                "trim_end": 60,
            }]
            self.assertFalse(store.has_segment_latents(folder, entry))

            # Tier 1 (_mem.zip) must be queried with context-shifted raw indices [22 + 26, 22 + 5] = [48, 27].
            seen_tier1_indices = []
            def _capture_tier1(_dir, _entry, idxs):
                seen_tier1_indices.append(list(idxs))
                return None

            with mock.patch.object(store, "load_memory_frames", side_effect=_capture_tier1):
                pixels = visual_memory.load_pixels(folder, entries, recs)
            self.assertEqual(seen_tier1_indices, [[22 + 26, 22 + 5]])
            # Tier 2 (MP4) must read clip-local indices [26, 5] directly (NOT shifted back by 22!).
            self.assertIsNotNone(pixels[0])
            sampled, timestamps = pixels[0]
            self.assertEqual(timestamps, [0.0, 21 / timing.FPS])
            self.assertAlmostEqual(float(sampled[0].mean()) * 255.0, levels[26], delta=4.0)
            self.assertAlmostEqual(float(sampled[1].mean()) * 255.0, levels[5], delta=4.0)

    def test_speaking_same_scene_cut_selected_memory_preserves_retimed_cut_tail(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = _make_entry(1, "b1", 90, context=0, played=90, width=32, height=32)
            store.save_segment(
                folder,
                entry,
                torch.zeros(1, 24, timing.tokens_for_frames(90), 2, 2),
                torch.zeros(1, 32, 2, 10),
                None,
            )
            entries = {1: entry}

            # Case 1: slowed predecessor (speed=0.5, played=90, visible=180) and user selects visible frame 85
            # (which collides numerically with raw played - 5 == 85). Speaking same-scene cut must keep BOTH
            # the user-selected mid-clip frame and the auto-appended cut-tail moment mapped to the true tail.
            tl_slow = parse(
                [
                    box("b1", 90, prompt="Wide shot in hall.", cut=True, new_scene=True, memory="off", speed=0.5),
                    box(
                        "b2",
                        68,
                        prompt='Alice says "<d>Hello there.</d>"',
                        cut=True,
                        new_scene=False,
                        memory="selected",
                        memories=[{"box": "b1", "frame": 85}],
                    ),
                ],
                requires=["clip-edits-1"],
            )
            self.assertFalse(rules.replays_previous(tl_slow, 1))
            sources_slow = rules.memory_sources(tl_slow, 1)
            self.assertEqual(
                sources_slow,
                [(0, 85, "visual continuity"), (0, 85, "the moment before this cut")],
            )
            recs_slow = visual_memory.records(tl_slow, 1, folder, entries, lambda _i, _e: True, width=32, height=32)
            self.assertEqual(len(recs_slow), 2)
            # User-selected visible frame 85 at 0.5x maps to mid-clip (floor(85 * 0.5 + 0.5) == 43).
            self.assertEqual(recs_slow[0]["label"], "visual continuity")
            self.assertEqual(recs_slow[0]["frame"], 43)
            # Auto-appended cut tail maps to true tail: 90 - _retimed_window_span(5, 0.5) = 90 - 3 = 87.
            self.assertEqual(recs_slow[1]["label"], "the moment before this cut")
            self.assertEqual(recs_slow[1]["frame"], 87)

            # Case 2: reversed + trimmed predecessor (reverse=True, trim_in=10, trim_out=80).
            # Auto-appended cut tail must map to trim_in=10 (true reversed cut tail), while user-selected
            # visible frame 20 maps via reversed visible offset (80 - 20 - 5 = 55).
            tl_rev = parse(
                [
                    box(
                        "b1",
                        90,
                        prompt="Wide shot in hall.",
                        cut=True,
                        new_scene=True,
                        memory="off",
                        reverse=True,
                        trim_in=10,
                        trim_out=80,
                    ),
                    box(
                        "b2",
                        68,
                        prompt='Alice says "<d>Hello there.</d>"',
                        cut=True,
                        new_scene=False,
                        memory="selected",
                        memories=[{"box": "b1", "frame": 20}],
                    ),
                ],
                requires=["clip-edits-1"],
            )
            self.assertFalse(rules.replays_previous(tl_rev, 1))
            recs_rev = visual_memory.records(tl_rev, 1, folder, entries, lambda _i, _e: True, width=32, height=32)
            self.assertEqual(len(recs_rev), 2)
            self.assertEqual(recs_rev[0]["label"], "visual continuity")
            self.assertEqual(recs_rev[0]["frame"], 55)
            self.assertEqual(recs_rev[1]["label"], "the moment before this cut")
            self.assertEqual(recs_rev[1]["frame"], 10)

    def test_retimed_frame_indices_clamps_trim_in_on_short_source_take(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = _make_entry(1, "b1", 40, context=0, played=40, width=32, height=32)
            record = {
                "box": "b1",
                "index": 1,
                "frame": 50,
                "tokens": 2,
                "frames": 5,
                "whole": False,
                "label": "visual continuity",
                "speed": 1.0,
                "reverse": True,
                "trim_in": 50,
                "trim_end": 80,
            }
            local_indices, ctx = visual_memory._retimed_frame_indices(record, entry, folder, 5)
            self.assertEqual(ctx, 0)
            self.assertEqual(local_indices, [39, 39, 39, 39, 39])

    def test_map_retimed_moment_explicit_is_tail_override_and_fallback(self):
        # Explicit is_tail=True overrides non-tail label and short visible frame offset on sped-up/reversed clips.
        # Sped-up 2.0x over [10, 80): span = 9 -> upper = 71; reversed -> trim_in = 10.
        self.assertEqual(
            visual_memory._map_retimed_moment(
                30, 10, 80, 90, 2.0, False, "earlier landmark showing Kira", is_tail=True
            ),
            71,
        )
        self.assertEqual(
            visual_memory._map_retimed_moment(
                65, 10, 80, 90, 1.0, True, "earlier landmark showing Kira", is_tail=True
            ),
            10,
        )
        # Explicit is_tail=False prevents tail hijack even when frame >= base_frames - 5 and label matches tail labels.
        # Slow-motion 0.5x over [0, 41) -> 82 visible frames; visible frame 60 maps to 30, not upper=38.
        self.assertEqual(
            visual_memory._map_retimed_moment(
                60, 0, 41, 41, 0.5, False, "the moment before this cut", is_tail=False
            ),
            30,
        )
        # Omitting is_tail preserves label-based fallback for cast/scene/scene_tail callers.
        self.assertEqual(
            visual_memory._map_retimed_moment(
                85, 10, 80, 90, 0.5, True, "showing <Subject 1>", is_selected=False
            ),
            10,
        )
        self.assertEqual(
            visual_memory._map_retimed_moment(
                85, 10, 80, 90, 0.5, False, "the moment before this cut", is_selected=False
            ),
            77,
        )

    def test_framepack_retimed_pins_midpoints_and_cast_tails(self):
        # 1) Slow-motion 0.5x 41f clip (82 visible frames): explicit pin at 60 maps to source 30.
        tl_slow = parse(
            [
                box("b1", 41, exact=True, prompt="Slow hall.", cut=True, new_scene=True, memory="off", speed=0.5),
                box(
                    "b2", 22, prompt="Next scene.", cut=True, new_scene=True, memory="framepack",
                    memories=[{"box": "b1", "frame": 60, "label": "pinned slow"}],
                ),
            ],
            requires=["clip-edits-1"],
        )
        entries_41 = {1: _make_entry(1, "b1", 41)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_slow = visual_memory.records(tl_slow, 1, "", entries_41, lambda _i, _e: True)
        self.assertEqual(len(recs_slow), 1)
        self.assertEqual(recs_slow[0]["frame"], 30)

        # 2) Sped-up 2.0x 121f clip (61 visible frames): continuation pre-carry resolves to interior source 34.
        tl_fast_cont = parse(
            [
                box("b1", 121, exact=True, prompt="Fast hall.", cut=True, new_scene=True, memory="off", speed=2.0),
                box("b2", 22, prompt="Continue.", cut=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )
        entries_121 = {1: _make_entry(1, "b1", 121)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_cont = visual_memory.records(tl_fast_cont, 1, "", entries_121, lambda _i, _e: True)
        self.assertEqual([r["frame"] for r in recs_cont], [0, 34])

        # 3) Reversed recurring cast tail resolves to trim_in while bible entity pin maps as a pin.
        bible_tail = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Kira", "pictures": [], "description": "Coat.", "looks": []},
                {"id": "e2", "kind": "place", "name": "Hall", "pictures": [], "description": "Marble.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rain.", "looks": []},
            ]
        }
        tl_cast_rev = parse(
            [
                box(
                    "b1", 90, prompt="Kira in hall.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=15, trim_out=85,
                    schedule={"entities": ["e1"], "place": "e2"},
                ),
                box(
                    "b2", 22, prompt="Kira on street.", cut=True, new_scene=True, memory="framepack",
                    schedule={"entities": ["e1"], "place": "e3"},
                ),
            ],
            requires=["clip-edits-1"],
            bible=bible_tail,
        )
        entries_90 = {1: _make_entry(1, "b1", 90)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_cast = visual_memory.records(tl_cast_rev, 1, "", entries_90, lambda _i, _e: True)
        self.assertEqual(len(recs_cast), 1)
        self.assertEqual(recs_cast[0]["frame"], 15)

        bible_pin = {
            "entities": [
                {
                    "id": "e1", "kind": "character", "name": "Kira", "pictures": [],
                    "description": "Coat.", "looks": [], "pins": [{"box": "b1", "frame": 60}],
                },
                {"id": "e2", "kind": "place", "name": "Hall", "pictures": [], "description": "Marble.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rain.", "looks": []},
            ]
        }
        tl_bible_pin = parse(
            [
                box(
                    "b1", 41, exact=True, prompt="Kira in hall.", cut=True, new_scene=True, memory="off",
                    speed=0.5, schedule={"entities": ["e1"], "place": "e2"},
                ),
                box(
                    "b2", 22, prompt="Kira on street.", cut=True, new_scene=True, memory="framepack",
                    schedule={"entities": ["e1"], "place": "e3"},
                ),
            ],
            requires=["clip-edits-1"],
            bible=bible_pin,
        )
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs_pin = visual_memory.records(tl_bible_pin, 1, "", entries_41, lambda _i, _e: True)
        self.assertEqual(len(recs_pin), 1)
        self.assertEqual(recs_pin[0]["frame"], 30)


class RetimedAudioExportAndLayoutKeyTest(unittest.TestCase):
    def test_layout_key_and_base_dialogue_invariant_under_retiming(self):
        from h3_continuity import dialogue

        rec_file = {"filename": "dialog.wav", "subfolder": "", "type": "input"}
        sha = "a" * 64
        base_doc = {
            "version": 1,
            "requires": ["clip-edits-1", "box-audio-windows-1", "dialogue-cues-1"],
            "boxes": [{"id": "b1", "frames": 96, "exact": True, "prompt": "Speaker on screen"}],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "box_windows": {
                        "version": 1,
                        "source": {"file": rec_file},
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 4.0},
                        "by_box": {"b1": {"offset": 0.0, "source_start": 0.0, "duration": 4.0}},
                    },
                }
            ],
            "dialogue": {
                "version": 1,
                "cues": [
                    {
                        "id": "c1",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 2.5,
                        "end": 3.5,
                        "text": "Late cue on base take",
                        "speaker": "Alex",
                        "portrayal": "on_screen",
                    }
                ],
            },
            "timed_text": {
                "version": 1,
                "source_name": "sub.srt",
                "source_sha256": sha,
                "direction": "",
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "start": 0.0,
                "source_start": 0.0,
                "duration": 4.0,
                "cues": [{"id": "t1", "start": 2.5, "end": 3.5, "text": "Late title"}],
            },
        }
        tl_1x = rules.parse(json.dumps(base_doc))
        fast_doc = {**base_doc, "boxes": [{**base_doc["boxes"][0], "speed": 2.0}]}
        tl_2x = rules.parse(json.dumps(fast_doc))

        self.assertEqual(rules.layout_key(tl_1x, 0, 39), rules.layout_key(tl_2x, 0, 39))
        self.assertEqual(rules.text_window(tl_1x, 0, 39)["cues"], rules.text_window(tl_2x, 0, 39)["cues"])
        self.assertEqual(rules.frame_text(tl_1x, 0, 72, 0)["visible_text"], ["Late title"])
        self.assertEqual(rules.frame_text(tl_1x, 0, 72, 0), rules.frame_text(tl_2x, 0, 72, 0))
        self.assertEqual(dialogue.box_events(tl_1x, 0, 39), dialogue.box_events(tl_2x, 0, 39))
        self.assertTrue(dialogue.speaks(tl_1x, 0))
        self.assertTrue(dialogue.speaks(tl_2x, 0))

    def test_nodes_audio_parts_retimed_stack_omits_trim_in_and_emits_retime_metadata(self):
        from h3_continuity import nodes

        tl = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "requires": ["clip-edits-1"],
                    "boxes": [{"id": "b1", "frames": 96, "exact": True, "trim_in": 24, "trim_out": 72, "speed": 0.5, "prompt": "Slow"}],
                }
            )
        )
        entry = {
            "index": 1,
            "frames": 96,
            "played": 96,
            "trim_in": 24,
            "stack": {"frames": 96},
            "timeline": {"box": "b1"},
        }
        parts = nodes.audio_parts({"segments": [entry]}, [(entry, 0, 96, False)], timeline=tl)
        self.assertEqual(len(parts), 1)
        cov = parts[0]["coverage"][0]
        self.assertEqual(cov["first"], 0)
        self.assertEqual(cov["frames"], 96)
        self.assertEqual(cov["speed"], 0.5)
        self.assertEqual(cov["reverse"], False)
        self.assertEqual(cov["visible_frames"], 96)

    def test_audio_tracks_samples_flips_reversed_window_and_unsliced_span(self):
        from h3_continuity import audio_tracks

        wave = torch.arange(10, dtype=torch.float32).unsqueeze(0)
        source = {"waveform": wave, "sample_rate": 10}
        win = {"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.2, "duration": 0.4, "reverse": True}
        out = audio_tracks.samples(source, [win], 0, 10)
        # Source [2, 6) = [2, 3, 4, 5] reversed into output [0, 4) = [5, 4, 3, 2]
        self.assertEqual(out[0, :4].tolist(), [5.0, 4.0, 3.0, 2.0])
        self.assertEqual(out[0, 4:].tolist(), [0.0] * 6)

        resolved = [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}]
        sliced_rev_win = [{"box": "b1", "offset": 2.0, "start": 0.0, "source_start": 2.0, "duration": 2.0, "reverse": True}]
        span_start, span_end = audio_tracks._unsliced_clip_span({}, resolved, sliced_rev_win)
        self.assertAlmostEqual(span_start, 0.0)
        self.assertAlmostEqual(span_end, 4.0)


if __name__ == "__main__":
    unittest.main()
