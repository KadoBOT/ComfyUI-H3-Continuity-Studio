import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np


def _ensure_optional_comfy_stubs():
    """Allow importing tools.measure in standalone Python environments without ComfyUI runtime deps."""
    if importlib.util.find_spec("torch") is None and "torch" not in sys.modules:
        torch_stub = types.ModuleType("torch")
        torch_stub.Tensor = object
        sys.modules["torch"] = torch_stub
    if importlib.util.find_spec("PIL") is None and "PIL" not in sys.modules:
        pil_stub = types.ModuleType("PIL")
        pil_stub.Image = types.ModuleType("PIL.Image")
        sys.modules["PIL"] = pil_stub
        sys.modules["PIL.Image"] = pil_stub.Image
    if importlib.util.find_spec("safetensors") is None and "safetensors" not in sys.modules:
        st_stub = types.ModuleType("safetensors")
        st_stub.safe_open = lambda *args, **kwargs: None
        st_torch = types.ModuleType("safetensors.torch")
        st_torch.save_file = lambda *args, **kwargs: None
        sys.modules["safetensors"] = st_stub
        sys.modules["safetensors.torch"] = st_torch
    if importlib.util.find_spec("comfy_api") is None and "comfy_api" not in sys.modules:
        comfy_api = types.ModuleType("comfy_api")
        latest = types.ModuleType("comfy_api.latest")
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
        video_types.set_video_color_properties = lambda *args, **kwargs: None
        video_types.video_stream_color_space = lambda *args, **kwargs: "sRGB"
        sys.modules["comfy_api"] = comfy_api
        sys.modules["comfy_api.latest"] = latest
        sys.modules["comfy_api.latest._input_impl"] = input_impl
        sys.modules["comfy_api.latest._input_impl.video_types"] = video_types


_ensure_optional_comfy_stubs()

from tools import measure as measure_cli  # noqa: E402

H, W = 32, 48


def _flat_frame(value=120):
    return np.full((H, W, 3), value, dtype=np.uint8)


def _textured_frame(seed, amplitude=25.0):
    rng = np.random.default_rng(seed)
    base = np.full((H, W), 120.0)
    blocks = rng.normal(0, amplitude, (H // 3 + 1, W // 3 + 1)).repeat(3, 0).repeat(3, 1)[:H, :W]
    arr = np.clip(base + blocks, 0, 255).astype(np.uint8)
    return np.repeat(arr[..., None], 3, axis=2)


def _write_manifest(folder, segments):
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump({"segments": segments}, handle)


class MeasureCliTest(unittest.TestCase):
    def test_48fps_scales_indices_and_carries_true_last_frame(self):
        # 48 timeline frames at 48 fps -> 96 native frames; expected native indices 0, 2, ..., 94.
        seg1_frames = {i: _textured_frame(100 + i) for i in range(96)}
        seg2_frames = {i: _textured_frame(200 + i) for i in range(96)}
        read_calls = []

        def fake_read_frames(path, indices):
            read_calls.append((os.path.basename(path), list(indices)))
            source = seg1_frames if os.path.basename(path) == "seg1.mp4" else seg2_frames
            return {idx: source[idx] for idx in indices}

        holds_inputs = []
        orig_holds = measure_cli.check_frames.holds

        def spy_holds(frames):
            holds_inputs.append(frames)
            return orig_holds(frames)

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "played": 48, "video": {"file": "seg1.mp4", "frames": 96, "fps": 48}},
                {"index": 2, "played": 48, "context_frames": 17, "video": {"file": "seg2.mp4", "frames": 96, "fps": 48}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames), \
                 mock.patch.object(measure_cli.check_frames, "holds", side_effect=spy_holds):
                rows = measure_cli.measure(tmp, every=8)

        expected_indices = [2 * i for i in range(48)]
        self.assertEqual(read_calls, [("seg1.mp4", expected_indices), ("seg2.mp4", expected_indices)])
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(holds_inputs[0]), 48)
        self.assertEqual(len(holds_inputs[1]), 49)
        # Continuing segment must receive seg1's true last played frame (native index 94), not midpoint 47.
        np.testing.assert_array_equal(holds_inputs[1][0], seg1_frames[94])

    def test_24fps_baseline_behavior_unchanged(self):
        seg_frames = {i: _textured_frame(i) for i in range(24)}
        read_calls = []

        def fake_read_frames(path, indices):
            read_calls.append(list(indices))
            return {idx: seg_frames[idx] for idx in indices}

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "played": 24, "video": {"file": "seg1.mp4", "frames": 24, "fps": 24}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames):
                rows = measure_cli.measure(tmp, every=8)

        self.assertEqual(read_calls, [list(range(24))])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["texture_ratio"], [1.0, 1.0, 1.0])

    def test_flat_frames_guard_zero_baseline_and_emit_valid_json_nulls(self):
        seg1_frames = {i: _flat_frame(0) for i in range(8)}
        seg2_frames = {i: _textured_frame(i) for i in range(8)}

        def fake_read_frames(path, indices):
            source = seg1_frames if os.path.basename(path) == "seg1.mp4" else seg2_frames
            return {idx: source[idx] for idx in indices}

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "played": 8, "video": {"file": "seg1.mp4", "frames": 8, "fps": 24}},
                {"index": 2, "played": 8, "video": {"file": "seg2.mp4", "frames": 8, "fps": 24}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames):
                rows = measure_cli.measure(tmp, every=4)

        self.assertEqual(rows[0]["texture_ratio"], [None, None, None])
        self.assertEqual(rows[1]["texture_ratio"], [None, None, None])
        for row in rows:
            serialized = json.dumps(row, allow_nan=False)
            self.assertIn('"texture_ratio": [null, null, null]', serialized)

    def test_missing_fps_defaults_to_24(self):
        seg_frames = {i: _textured_frame(i) for i in range(16)}
        read_calls = []

        def fake_read_frames(path, indices):
            read_calls.append(list(indices))
            return {idx: seg_frames[idx] for idx in indices}

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "played": 16, "video": {"file": "seg1.mp4", "frames": 16}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames):
                rows = measure_cli.measure(tmp, every=8)

        self.assertEqual(read_calls, [list(range(16))])
        self.assertEqual(len(rows), 1)

    def test_missing_played_avoids_double_scaling_native_video_frames(self):
        # Entry without `played` or `frames`: 96 native frames at 48 fps => 48 timeline frames, not 96 scaled.
        seg_frames = {i: _textured_frame(i) for i in range(96)}
        read_calls = []

        def fake_read_frames(path, indices):
            read_calls.append(list(indices))
            return {idx: seg_frames[idx] for idx in indices}

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "video": {"file": "seg1.mp4", "frames": 96, "fps": 48}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames):
                rows = measure_cli.measure(tmp, every=8)

        self.assertEqual(read_calls, [[2 * i for i in range(48)]])
        self.assertEqual(len(rows), 1)

    def test_missing_played_uses_frames_minus_context_frames(self):
        # Matches store.played_frames(entry): 65 - 17 = 48 timeline frames at 48 fps.
        seg_frames = {i: _textured_frame(i) for i in range(96)}
        read_calls = []

        def fake_read_frames(path, indices):
            read_calls.append(list(indices))
            return {idx: seg_frames[idx] for idx in indices}

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "frames": 65, "context_frames": 17, "video": {"file": "seg1.mp4", "frames": 96, "fps": 48}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames):
                rows = measure_cli.measure(tmp, every=8)

        self.assertEqual(read_calls, [[2 * i for i in range(48)]])
        self.assertEqual(len(rows), 1)

    def test_non_integer_fps_clamps_and_deduplicates_indices(self):
        # 30 fps with 25 timeline frames but only 30 native frames: indices >= 30 clamp to 29 and deduplicate.
        seg_frames = {i: _textured_frame(i) for i in range(30)}
        read_calls = []

        def fake_read_frames(path, indices):
            read_calls.append(list(indices))
            return {idx: seg_frames[idx] for idx in indices}

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "played": 25, "video": {"file": "seg1.mp4", "frames": 30, "fps": 30}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames):
                rows = measure_cli.measure(tmp, every=8)

        self.assertEqual(len(read_calls), 1)
        self.assertLessEqual(max(read_calls[0]), 29)
        self.assertEqual(read_calls[0], sorted(set(read_calls[0])))
        self.assertEqual(len(rows), 1)

    def test_empty_segment_is_skipped_and_resets_previous_last(self):
        seg_frames = {i: _textured_frame(i) for i in range(16)}
        holds_inputs = []
        orig_holds = measure_cli.check_frames.holds

        def spy_holds(frames):
            holds_inputs.append(frames)
            return orig_holds(frames)

        def fake_read_frames(path, indices):
            return {idx: seg_frames[idx] for idx in indices}

        with tempfile.TemporaryDirectory() as tmp:
            _write_manifest(tmp, [
                {"index": 1, "played": 16, "video": {"file": "seg1.mp4", "frames": 16, "fps": 24}},
                {"index": 2, "played": 0, "video": {"file": "seg2.mp4", "frames": 16, "fps": 24}},
                {"index": 3, "played": 16, "context_frames": 8, "video": {"file": "seg3.mp4", "frames": 16, "fps": 24}},
                {"index": 4, "played": 16, "video": {"file": "seg4.mp4", "frames": 0, "fps": 24}},
            ])
            with mock.patch.object(measure_cli.media, "read_frames", side_effect=fake_read_frames), \
                 mock.patch.object(measure_cli.check_frames, "holds", side_effect=spy_holds):
                rows = measure_cli.measure(tmp, every=8)

        self.assertEqual([r["segment"] for r in rows], [1, 3])
        # Segment 3 follows skipped empty segment 2, so previous_last was reset and not prepended.
        self.assertEqual(len(holds_inputs[1]), 16)


if __name__ == "__main__":
    unittest.main()
