"""Unit and regression tests for shared PTS-indexed keyframe seeking in media.py and visual_memory.py."""
from fractions import Fraction
import os
import shutil
import tempfile
import unittest
from unittest import mock

import av
import numpy as np
import torch

from h3_continuity import color as color_mod, media, timing, visual_memory


def _make_distinct_frame(idx: int, width: int, height: int) -> np.ndarray:
    """Create a visually distinct RGB24 frame for index `idx` that survives H.264 compression."""
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[:, :, 0] = (idx * 17 + 23) % 216 + 20
    arr[:, :, 1] = (idx * 31 + 59) % 216 + 20
    arr[:, :, 2] = (idx * 47 + 97) % 216 + 20
    # Add a position-dependent bright block so every frame is uniquely identifiable.
    bx = (idx * 7) % max(1, width - 8)
    by = (idx * 5) % max(1, height - 8)
    arr[by:by + 8, bx:bx + 8, :] = 240
    return arr


def _write_test_mp4(
    path: str,
    frame_count: int,
    *,
    width: int = 64,
    height: int = 64,
    fps: int = 24,
    gop: int = 24,
    b_frames: int = 0,
    vfr: bool = False,
    start_pts: int = 0,
) -> None:
    """Write an H.264 MP4 with configurable GOP, B-frames, VFR timestamps, and non-zero start PTS."""
    with av.open(path, mode="w") as container:
        stream = container.add_stream("libx264", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        if vfr or start_pts:
            stream.time_base = Fraction(1, 90000)
        opts = {
            "g": str(gop),
            "keyint_min": str(gop),
            "sc_threshold": "0",
            "bf": str(b_frames),
            "preset": "ultrafast",
            "crf": "18",
        }
        stream.options = opts
        cur_pts = start_pts
        for idx in range(frame_count):
            frame = av.VideoFrame.from_ndarray(_make_distinct_frame(idx, width, height), format="rgb24")
            if vfr:
                frame.pts = cur_pts
                # Variable frame durations: 2500, 3750, 5000 ticks at 90 kHz.
                cur_pts += (2500, 3750, 5000)[idx % 3]
            elif start_pts:
                frame.pts = cur_pts
                cur_pts += 90000 // fps
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode(None):
            container.mux(pkt)


def _reference_read_frames_sequential(path: str, indices) -> dict[int, np.ndarray]:
    """Ground-truth linear frame-0 decoder matching the original read_frames behavior."""
    wanted = set(indices)
    end = max(wanted)
    found, last = {}, None
    with av.open(path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if number in wanted:
                found[number] = frame.to_ndarray(format="rgb24")
            if number >= end:
                break
            last = frame
        if wanted - found.keys():
            if last is None:
                raise ValueError(f"{os.path.basename(path)} has no frames")
            final = last.to_ndarray(format="rgb24")
            found.update({index: final for index in wanted - found.keys()})
    return found


def _reference_load_retimed_sequential(video_path: str, local_indices, width: int, height: int) -> torch.Tensor:
    """Ground-truth linear frame-0 retimed loader matching the original _load_retimed_video_frames."""
    _, _, src_w, src_h, src_rate, src_space = media._signature(video_path)
    target_w = int(width or src_w)
    target_h = int(height or src_h)
    with av.open(video_path) as container:
        src_count = sum(1 for p in container.demux(video=0) if p.pts is not None and p.size)
    picks, _ = media._picks(0, src_count, src_rate, Fraction(timing.FPS), Fraction(0))
    max_pick = len(picks) - 1
    pkt_indices = [picks[min(max(0, int(idx)), max_pick)] for idx in local_indices]
    needed = set(pkt_indices)
    max_needed = max(needed)
    decoded_by_pkt = {}
    last_rgb = None
    with av.open(video_path) as container:
        for number, frame in enumerate(container.decode(video=0)):
            if number > max_needed:
                break
            if number in needed:
                last_rgb = media._frame_to_rgb(frame, src_space, "sRGB", target_w, target_h, color_mod)
                decoded_by_pkt[number] = last_rgb
    ordered = [decoded_by_pkt.get(pkt, last_rgb) for pkt in pkt_indices]
    return torch.from_numpy(np.stack(ordered, axis=0)).float()


class _InstrumentedContainer:
    """Proxy around an av InputContainer recording decode/demux/seek activity."""

    def __init__(self, inner, stats: dict, *, force_zero_stream_frames: bool = False, overshoot_once: bool = False):
        self._inner = inner
        self._stats = stats
        self._stats["opens"] = self._stats.get("opens", 0) + 1
        self._force_zero_stream_frames = force_zero_stream_frames
        self._overshoot_once = overshoot_once
        self._overshoot_triggered = False

    def __enter__(self):
        self._inner.__enter__()
        return self

    def __exit__(self, *args):
        return self._inner.__exit__(*args)

    @property
    def streams(self):
        if not self._force_zero_stream_frames:
            return self._inner.streams
        return _ZeroFramesStreamsProxy(self._inner.streams)

    def demux(self, *args, **kwargs):
        self._stats["demux_calls"] += 1
        unwrapped_args = tuple(getattr(a, "_inner", a) for a in args)
        for pkt in self._inner.demux(*unwrapped_args, **kwargs):
            self._stats["demux_packets"] += 1
            yield pkt

    def seek(self, offset, *args, **kwargs):
        self._stats["seek_calls"] += 1
        if "stream" in kwargs and hasattr(kwargs["stream"], "_inner"):
            kwargs["stream"] = kwargs["stream"]._inner
        if self._overshoot_once and not self._overshoot_triggered and offset > 0:
            self._overshoot_triggered = True
            # Deliberately overshoot past the requested keyframe so retry logic is exercised.
            return self._inner.seek(offset + 10**9, *args, **kwargs)
        return self._inner.seek(offset, *args, **kwargs)

    def decode(self, *args, **kwargs):
        self._stats["decode_calls"] += 1
        unwrapped_args = tuple(getattr(a, "_inner", a) for a in args)
        for frame in self._inner.decode(*unwrapped_args, **kwargs):
            self._stats["decoded_frames"] += 1
            yield frame

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _ZeroFramesStreamProxy:
    def __init__(self, inner):
        self._inner = inner

    @property
    def frames(self):
        return 0

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _ZeroFramesStreamsProxy:
    def __init__(self, inner):
        self._inner = inner

    @property
    def video(self):
        return [_ZeroFramesStreamProxy(s) for s in self._inner.video]

    def __getattr__(self, name):
        return getattr(self._inner, name)


class PTSKeyframeSeekingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="h3c-pts-seek-")
        cls.cfr_300 = os.path.join(cls.tmpdir, "cfr_300_gop24.mp4")
        cls.bframe_240 = os.path.join(cls.tmpdir, "bframe_240_gop24.mp4")
        cls.vfr_144 = os.path.join(cls.tmpdir, "vfr_144_gop24.mp4")
        cls.nonzero_pts_144 = os.path.join(cls.tmpdir, "nonzero_pts_144.mp4")
        cls.short_30 = os.path.join(cls.tmpdir, "short_30.mp4")

        _write_test_mp4(cls.cfr_300, 300, gop=24, b_frames=0)
        _write_test_mp4(cls.bframe_240, 240, gop=24, b_frames=2)
        _write_test_mp4(cls.vfr_144, 144, gop=24, b_frames=0, vfr=True)
        _write_test_mp4(cls.nonzero_pts_144, 144, gop=24, b_frames=2, start_pts=90000)
        _write_test_mp4(cls.short_30, 30, gop=24, b_frames=0)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def _assert_bit_identical(self, path: str, indices) -> None:
        expected = _reference_read_frames_sequential(path, indices)
        actual = media.read_frames(path, indices)
        self.assertEqual(set(actual.keys()), set(expected.keys()))
        for idx in expected:
            self.assertEqual(actual[idx].dtype, np.uint8)
            self.assertEqual(actual[idx].shape, expected[idx].shape)
            np.testing.assert_array_equal(actual[idx], expected[idx], err_msg=f"frame {idx} mismatch in {path}")

    def test_cfr_bit_identical_across_access_patterns(self):
        for name, indices in (
            ("edge_pair", [0, 299]),
            ("single_trailing", [299]),
            ("trailing_5", [295, 296, 297, 298, 299]),
            ("sparse_multi_gop", [0, 75, 160, 299]),
            ("gop_boundary_span", [238, 239, 240, 241, 242]),
            ("out_of_range_tail", [0, 300, 999]),
            ("only_out_of_range", [500]),
            ("short_prefix", [0, 12, 35]),
            ("dense_full", range(300)),
        ):
            with self.subTest(pattern=name):
                self._assert_bit_identical(self.cfr_300, indices)

    def test_bframes_bit_identical(self):
        for indices in ([0, 239], [239], [235, 236, 237, 238, 239], [50, 120, 200, 250]):
            with self.subTest(indices=indices):
                self._assert_bit_identical(self.bframe_240, indices)

    def test_vfr_bit_identical(self):
        for indices in ([0, 143], [143], [139, 140, 141, 142, 143], [10, 70, 130, 200]):
            with self.subTest(indices=indices):
                self._assert_bit_identical(self.vfr_144, indices)

    def test_nonzero_start_pts_with_bframes_bit_identical(self):
        for indices in ([0, 143], [143], [60, 110, 143], [0, 200]):
            with self.subTest(indices=indices):
                self._assert_bit_identical(self.nonzero_pts_144, indices)

    def test_short_clip_uses_fast_sequential_without_demux(self):
        stats = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}
        orig_open = av.open

        def tracked_open(*args, **kwargs):
            return _InstrumentedContainer(orig_open(*args, **kwargs), stats)

        with mock.patch.object(media.av, "open", side_effect=tracked_open):
            actual = media.read_frames(self.short_30, [0, 15, 29])
        expected = _reference_read_frames_sequential(self.short_30, [0, 15, 29])
        for idx in expected:
            np.testing.assert_array_equal(actual[idx], expected[idx])
        self.assertEqual(stats["opens"], 1)
        self.assertEqual(stats["demux_calls"], 0)
        self.assertEqual(stats["seek_calls"], 0)

    def test_regression_multi_gop_decoded_frame_budget(self):
        """Reading [0, last_idx] or trailing 5 frames on 300f GOP=24 must decode <= 2 GOPs + margin."""
        gop = 24
        max_allowed = 2 * gop + 8  # 56 frames vs 300 linear frames
        orig_open = av.open

        for label, indices in (
            ("edges", [0, 299]),
            ("trailing_5", [295, 296, 297, 298, 299]),
            ("single_last", [299]),
            ("out_of_range", [0, 999]),
        ):
            with self.subTest(case=label):
                stats = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}

                def tracked_open(*args, **kwargs):
                    return _InstrumentedContainer(orig_open(*args, **kwargs), stats)

                with mock.patch.object(media.av, "open", side_effect=tracked_open):
                    found = media.read_frames(self.cfr_300, indices)
                self.assertEqual(stats["opens"], 1)
                self.assertGreater(stats["seek_calls"], 0)
                self.assertLessEqual(
                    stats["decoded_frames"],
                    max_allowed,
                    f"{label} decoded {stats['decoded_frames']} frames (budget <= {max_allowed})",
                )
                expected = _reference_read_frames_sequential(self.cfr_300, indices)
                for idx in expected:
                    np.testing.assert_array_equal(found[idx], expected[idx])

    def test_audio_only_mp4_raises_index_error(self):
        audio_only = os.path.join(self.tmpdir, "audio_only.mp4")
        with av.open(audio_only, mode="w") as container:
            astream = container.add_stream("aac", rate=32000)
            frame = av.AudioFrame.from_ndarray(np.zeros((1, 1024), dtype=np.float32), format="fltp", layout="mono")
            frame.sample_rate = 32000
            for pkt in astream.encode(frame):
                container.mux(pkt)
            for pkt in astream.encode():
                container.mux(pkt)

        with self.assertRaises(IndexError):
            media.read_frames(audio_only, [0])
        with self.assertRaises(IndexError):
            media.read_video_frames(audio_only, [0])

    def test_empty_video_stream_raises_value_error(self):
        class _EmptyVideoStream:
            frames = 0
            average_rate = Fraction(24, 1)

            class codec_context:
                name = "h264"
                extradata = b""
                width = 64
                height = 64

        class _EmptyContainer:
            class streams:
                video = [_EmptyVideoStream()]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def demux(self, *_args, **_kwargs):
                return iter(())

            def seek(self, *_args, **_kwargs):
                return None

            def decode(self, *_args, **_kwargs):
                return iter(())

        with mock.patch.object(media.av, "open", return_value=_EmptyContainer()):
            with self.assertRaises(ValueError):
                media.read_frames("empty.mp4", [0])

    def test_source_frames_uses_metadata_without_demux_and_falls_back_when_zero(self):
        orig_open = av.open

        # Case 1: stream.frames > 0 -> O(1), 0 demux calls
        stats_meta = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}
        with mock.patch.object(
            media.av, "open", side_effect=lambda *a, **kw: _InstrumentedContainer(orig_open(*a, **kw), stats_meta)
        ):
            count = media._source_frames(self.cfr_300, 0, None)
            count_offset = media._source_frames(self.cfr_300, 10, None)
        self.assertEqual(count, 300)
        self.assertEqual(count_offset, 290)
        self.assertEqual(stats_meta["demux_calls"], 0)

        # Case 2: stream.frames == 0 -> falls back to packet demuxing
        stats_zero = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}
        with mock.patch.object(
            media.av,
            "open",
            side_effect=lambda *a, **kw: _InstrumentedContainer(
                orig_open(*a, **kw), stats_zero, force_zero_stream_frames=True
            ),
        ):
            count_zero = media._source_frames(self.cfr_300, 0, None)
        self.assertEqual(count_zero, 300)
        self.assertEqual(stats_zero["demux_calls"], 1)

    def test_load_retimed_video_frames_single_open_and_identical_tensors(self):
        orig_open = av.open
        cases = (
            ("forward_tail", list(range(278, 300))),
            ("reversed_tail", list(range(299, 277, -1))),
            ("slowed_0_5x", [280 + i // 2 for i in range(22)]),
            ("sped_up_2x", [250 + i * 2 for i in range(22)]),
            ("short_head_reversed", list(range(21, -1, -1))),
        )
        for label, local_indices in cases:
            with self.subTest(case=label):
                expected = _reference_load_retimed_sequential(self.cfr_300, local_indices, 64, 64)
                stats = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}

                def tracked_open(*args, **kwargs):
                    return _InstrumentedContainer(orig_open(*args, **kwargs), stats)

                with mock.patch.object(media.av, "open", side_effect=tracked_open):
                    actual = visual_memory._load_retimed_video_frames(self.cfr_300, local_indices, 64, 64)

                self.assertEqual(stats["opens"], 1, f"{label} opened container {stats['opens']} times (expected 1)")
                self.assertEqual(actual.dtype, torch.float32)
                self.assertEqual(actual.shape, expected.shape)
                torch.testing.assert_close(actual, expected, rtol=0.0, atol=0.0)
                if min(local_indices) >= 240:
                    self.assertLessEqual(stats["decoded_frames"], 2 * 24 + 8)

    def test_load_retimed_video_frames_single_open_when_stream_frames_zero(self):
        orig_open = av.open
        local_indices = list(range(299, 289, -1))
        expected = _reference_load_retimed_sequential(self.cfr_300, local_indices, 64, 64)
        stats = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}

        def tracked_open(*args, **kwargs):
            return _InstrumentedContainer(orig_open(*args, **kwargs), stats, force_zero_stream_frames=True)

        with mock.patch.object(media.av, "open", side_effect=tracked_open):
            actual = visual_memory._load_retimed_video_frames(self.cfr_300, local_indices, 64, 64)

        self.assertEqual(stats["opens"], 1)
        self.assertEqual(stats["demux_calls"], 1)
        torch.testing.assert_close(actual, expected, rtol=0.0, atol=0.0)

    def test_overshoot_retry_and_sequential_fallbacks(self):
        orig_open = av.open
        expected_mid = _reference_read_frames_sequential(self.cfr_300, [0, 150])
        expected = _reference_read_frames_sequential(self.cfr_300, [0, 299])

        # Case 1: Simulated seek overshoot past frame 150 retries previous keyframe without sequential fallback.
        stats_ov = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}
        with mock.patch.object(
            media.av,
            "open",
            side_effect=lambda *a, **kw: _InstrumentedContainer(orig_open(*a, **kw), stats_ov, overshoot_once=True),
        ):
            actual_ov = media.read_frames(self.cfr_300, [0, 150])
        for idx in expected_mid:
            np.testing.assert_array_equal(actual_ov[idx], expected_mid[idx])
        self.assertEqual(stats_ov["opens"], 1)
        self.assertGreaterEqual(stats_ov["seek_calls"], 3)

        # Case 2: Unindexable stream falls back cleanly to sequential decoding.
        with mock.patch.object(media, "_build_video_pts_index", return_value=None):
            actual_fb = media.read_frames(self.cfr_300, [0, 299])
        for idx in expected:
            np.testing.assert_array_equal(actual_fb[idx], expected[idx])

        # Case 3: Seek OSError falls back cleanly to sequential decoding.
        class _BrokenSeekContainer(_InstrumentedContainer):
            def seek(self, *args, **kwargs):
                raise OSError("unseekable stream")

        stats_err = {"opens": 0, "demux_calls": 0, "demux_packets": 0, "seek_calls": 0, "decode_calls": 0, "decoded_frames": 0}
        with mock.patch.object(
            media.av,
            "open",
            side_effect=lambda *a, **kw: _BrokenSeekContainer(orig_open(*a, **kw), stats_err),
        ):
            actual_err = media.read_frames(self.cfr_300, [0, 299])
        for idx in expected:
            np.testing.assert_array_equal(actual_err[idx], expected[idx])


if __name__ == "__main__":
    unittest.main()
