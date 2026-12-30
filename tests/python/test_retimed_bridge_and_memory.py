"""Behavioral tests for retimed/reversed edit-bridge audio pinning and visual memory mapping/loading."""
import os
import tempfile
import unittest
from unittest import mock

import av
import numpy as np
import torch

from h3_continuity import stacks, store, timeline as rules, timeline_node, timing, visual_memory

from .helpers import box, parse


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


if __name__ == "__main__":
    unittest.main()
