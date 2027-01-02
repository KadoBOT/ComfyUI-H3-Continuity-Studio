"""Unit tests for on-demand cached proxy transcoding and GET /h3c/timeline/proxy."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from fractions import Fraction
from unittest import mock

try:
    import av
    import numpy as np
    _HAS_AV = True
except ImportError:
    _HAS_AV = False

try:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    _HAS_AIOHTTP = True
except ImportError:
    _HAS_AIOHTTP = False


def _make_synthetic_mp4(path: str, *, width: int = 256, height: int = 144, frames: int = 24,
                        fps: int = 24, with_audio: bool = True, max_b_frames: int = 0,
                        audio_rate: int = 48000, audio_codec: str = "aac") -> None:
    """Create a small deterministic H.264 video (optionally with audio) using PyAV."""
    with av.open(path, mode="w") as container:
        vstream = container.add_stream("libx264", rate=Fraction(fps, 1))
        vstream.width = width
        vstream.height = height
        vstream.pix_fmt = "yuv420p"
        vstream.options = {"crf": "28", "preset": "ultrafast"}
        vstream.codec_context.max_b_frames = max_b_frames

        astream = None
        if with_audio:
            astream = container.add_stream(audio_codec, rate=audio_rate, layout="stereo")

        for i in range(frames):
            arr = np.full((height, width, 3), (i * 10) % 256, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24").reformat(format="yuv420p")
            for pkt in vstream.encode(frame):
                container.mux(pkt)
        for pkt in vstream.encode(None):
            container.mux(pkt)

        if astream is not None:
            sample_count = int(audio_rate * frames / fps)
            t = np.linspace(0, frames / fps, sample_count, endpoint=False, dtype=np.float32)
            tone = (0.15 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
            if audio_codec == "pcm_s16le":
                pcm = np.clip(tone * 32767.0, -32768, 32767).astype(np.int16)
                interleaved = np.ascontiguousarray(np.stack([pcm, pcm], axis=1).reshape(1, -1))
                aframe = av.AudioFrame.from_ndarray(interleaved, format="s16", layout="stereo")
            else:
                stereo = np.ascontiguousarray(np.stack([tone, tone], axis=0))
                aframe = av.AudioFrame.from_ndarray(stereo, format="fltp", layout="stereo")
            aframe.sample_rate = audio_rate
            aframe.pts = 0
            for pkt in astream.encode(aframe):
                container.mux(pkt)
            for pkt in astream.encode(None):
                container.mux(pkt)


def _install_minimal_stubs(testcase: unittest.TestCase) -> None:
    """Install minimal stubs for missing ComfyUI/torch deps and restore cleanly in addCleanup."""
    added = []
    prior = {}

    def _put(name: str, mod: types.ModuleType) -> None:
        if name in sys.modules:
            prior[name] = sys.modules[name]
        else:
            added.append(name)
        sys.modules[name] = mod

    if "torch" not in sys.modules:
        try:
            importlib.import_module("torch")
        except ImportError:
            torch_mod = types.ModuleType("torch")
            torch_mod.__path__ = []
            torch_mod.Tensor = type("Tensor", (), {})
            _put("torch", torch_mod)

    if "safetensors" not in sys.modules:
        try:
            importlib.import_module("safetensors")
        except ImportError:
            st_mod = types.ModuleType("safetensors")
            st_mod.safe_open = object
            st_mod.SafetensorError = type("SafetensorError", (Exception,), {})
            st_torch_mod = types.ModuleType("safetensors.torch")
            st_torch_mod.save_file = object
            st_torch_mod.load_file = object
            _put("safetensors", st_mod)
            _put("safetensors.torch", st_torch_mod)

    if "folder_paths" not in sys.modules:
        try:
            importlib.import_module("folder_paths")
        except ImportError:
            fp_mod = types.ModuleType("folder_paths")
            fp_mod.get_output_directory = lambda: tempfile.gettempdir()
            fp_mod.get_input_directory = lambda: tempfile.gettempdir()
            fp_mod.get_temp_directory = lambda: tempfile.gettempdir()
            fp_mod.get_user_directory = lambda: tempfile.gettempdir()
            fp_mod.get_folder_paths = lambda *_a, **_k: []
            fp_mod.get_filename_list = lambda *_a, **_k: []
            fp_mod.get_full_path = lambda *_a, **_k: None
            _put("folder_paths", fp_mod)

    def _cleanup() -> None:
        for name in added:
            sys.modules.pop(name, None)
        for name, mod in prior.items():
            sys.modules[name] = mod

    testcase.addCleanup(_cleanup)


@unittest.skipUnless(_HAS_AV, "PyAV (av) and numpy are required for proxy transcoding tests")
class ProxyMediaTests(unittest.TestCase):
    def setUp(self) -> None:
        _install_minimal_stubs(self)
        self.media = importlib.import_module("h3_continuity.media")

    def test_proxy_dimensions_even_and_clamped(self) -> None:
        self.assertEqual(self.media.proxy_dimensions(1280, 720, "half"), (640, 360))
        self.assertEqual(self.media.proxy_dimensions(1280, 720, "quarter"), (320, 180))
        # Odd dimensions round down to even integers
        self.assertEqual(self.media.proxy_dimensions(1283, 723, "half"), (640, 360))
        self.assertEqual(self.media.proxy_dimensions(1283, 723, "quarter"), (320, 180))
        # Tiny dimensions clamp to >= 64 even integers while preserving aspect ratio
        self.assertEqual(self.media.proxy_dimensions(100, 80, "quarter"), (80, 64))
        self.assertEqual(self.media.proxy_dimensions(256, 144, "quarter"), (112, 64))
        self.assertEqual(self.media.proxy_dimensions(130, 130, "half"), (64, 64))
        with self.assertRaises(ValueError):
            self.media.proxy_dimensions(1280, 720, "full")
        with self.assertRaises(ValueError):
            self.media.proxy_dimensions(0, 720, "half")

    def test_transcode_proxy_video_preserves_audio_and_frames(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "seg_0001.mp4")
            dst_half = os.path.join(tmpdir, ".proxies", "half", "seg_0001_v1.mp4")
            dst_quarter = os.path.join(tmpdir, ".proxies", "quarter", "seg_0001_v1.mp4")
            _make_synthetic_mp4(src, width=256, height=144, frames=24, fps=24, with_audio=True)
            with open(src, "rb") as f:
                src_bytes_before = f.read()

            info_half = self.media.transcode_proxy_video(src, dst_half, "half")
            self.assertEqual((info_half["width"], info_half["height"]), (128, 72))
            self.assertEqual(info_half["frames"], 24)
            self.assertTrue(info_half["has_audio"])
            self.assertTrue(os.path.isfile(dst_half))

            with av.open(dst_half) as container:
                v = container.streams.video[0]
                self.assertEqual((v.width, v.height), (128, 72))
                self.assertEqual(v.codec_context.name, "h264")
                self.assertGreaterEqual(len(container.streams.audio), 1)
                self.assertEqual(container.streams.audio[0].codec_context.name, "aac")
                decoded = sum(1 for _ in container.decode(video=0))
                self.assertEqual(decoded, 24)

            info_q = self.media.transcode_proxy_video(src, dst_quarter, "quarter")
            # 256/4 = 64, 144/4 = 36 -> clamped to height 64 with aspect ratio preserved -> (112, 64)
            self.assertEqual((info_q["width"], info_q["height"]), (112, 64))
            self.assertEqual(info_q["frames"], 24)
            self.assertTrue(os.path.isfile(dst_quarter))

            # Original full-resolution file is untouched
            with open(src, "rb") as f:
                self.assertEqual(f.read(), src_bytes_before)

    def test_transcode_proxy_video_without_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "silent.mp4")
            dst = os.path.join(tmpdir, ".proxies", "half", "silent.mp4")
            _make_synthetic_mp4(src, width=192, height=128, frames=12, fps=24, with_audio=False)
            info = self.media.transcode_proxy_video(src, dst, "half")
            self.assertEqual((info["width"], info["height"]), (96, 64))
            self.assertEqual(info["frames"], 12)
            self.assertFalse(info["has_audio"])
            with av.open(dst) as container:
                self.assertEqual(len(container.streams.audio), 0)
                self.assertEqual(sum(1 for _ in container.decode(video=0)), 12)

    def test_transcode_proxy_video_b_frames_preserves_frame_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "bframes.mp4")
            dst = os.path.join(tmpdir, ".proxies", "half", "bframes.mp4")
            _make_synthetic_mp4(src, width=256, height=144, frames=24, fps=24, with_audio=True, max_b_frames=2)
            info = self.media.transcode_proxy_video(src, dst, "half")
            self.assertEqual(info["frames"], 24)
            with av.open(dst) as container:
                decoded = sum(1 for _ in container.decode(video=0))
                self.assertEqual(decoded, 24)

    def test_transcode_proxy_video_resamples_non_standard_audio_rate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "odd_audio.mkv")
            dst = os.path.join(tmpdir, ".proxies", "half", "odd_audio.mp4")
            _make_synthetic_mp4(
                src,
                width=192,
                height=128,
                frames=12,
                fps=24,
                with_audio=True,
                audio_rate=20000,
                audio_codec="pcm_s16le",
            )
            info = self.media.transcode_proxy_video(src, dst, "half")
            self.assertTrue(info["has_audio"])
            self.assertEqual(info["frames"], 12)
            with av.open(dst) as container:
                self.assertEqual(len(container.streams.audio), 1)
                self.assertEqual(container.streams.audio[0].codec_context.name, "aac")
                self.assertEqual(container.streams.audio[0].rate, 48000)

    def test_transcode_proxy_video_hdr_tone_maps_to_srgb(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "hdr_seg.mp4")
            dst = os.path.join(tmpdir, ".proxies", "half", "hdr_seg.mp4")
            _make_synthetic_mp4(src, width=192, height=128, frames=6, fps=24, with_audio=False)
            rgb_calls = []

            def fake_frame_to_rgb(frame, source_space, target_space, width, height, _color_mod):
                rgb_calls.append((source_space, target_space, width, height))
                return np.full((height, width, 3), 0.5, dtype=np.float32)

            fake_color_mod = types.ModuleType("h3_continuity.color")
            fake_color_mod.HDR_SPACES = ("HDR", "HDR PQ")
            with (
                mock.patch.dict(sys.modules, {"h3_continuity.color": fake_color_mod}),
                mock.patch.object(self.media, "video_stream_color_space", return_value="HDR PQ"),
                mock.patch.object(self.media, "_frame_to_rgb", side_effect=fake_frame_to_rgb),
                mock.patch.object(self.media, "_rgb_to_frame", wraps=self.media._rgb_to_frame) as spy_rgb_to_frame,
            ):
                info = self.media.transcode_proxy_video(src, dst, "half")
            self.assertEqual(info["frames"], 6)
            self.assertEqual(len(rgb_calls), 6)
            self.assertTrue(all(c == ("HDR PQ", "sRGB", 96, 64) for c in rgb_calls))
            self.assertEqual(spy_rgb_to_frame.call_count, 6)

    def test_transcode_proxy_video_failure_and_cancellation_leave_no_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "seg_0001.mp4")
            out_dir = os.path.join(tmpdir, ".proxies", "half")
            dst = os.path.join(out_dir, "seg_0001.mp4")
            _make_synthetic_mp4(src, width=192, height=128, frames=24, fps=24, with_audio=False)

            class _Cancelled(RuntimeError):
                pass

            checks = {"n": 0}

            def cancel_midway():
                checks["n"] += 1
                if checks["n"] >= 2:
                    raise _Cancelled("cancelled")

            with self.assertRaises(_Cancelled):
                self.media.transcode_proxy_video(src, dst, "half", check_cancel=cancel_midway)
            self.assertFalse(os.path.exists(dst))
            self.assertEqual([f for f in os.listdir(out_dir) if f.startswith(".proxy_")], [])

            bad_src = os.path.join(tmpdir, "corrupt.mp4")
            with open(bad_src, "wb") as f:
                f.write(b"not a valid mp4 file")
            with self.assertRaises(Exception):
                self.media.transcode_proxy_video(bad_src, dst, "half")
            self.assertFalse(os.path.exists(dst))
            self.assertEqual([f for f in os.listdir(out_dir) if f.startswith(".proxy_")], [])

    def test_proxy_encoder_threads_bounded_and_passed_to_video_stream(self) -> None:
        self.assertTrue(hasattr(self.media, "_proxy_encoder_threads"))
        for cpu_count, expected in [(None, 2), (1, 1), (2, 1), (4, 2), (8, 2), (32, 2)]:
            with mock.patch("h3_continuity.media.os.cpu_count", return_value=cpu_count):
                threads = self.media._proxy_encoder_threads()
                self.assertEqual(threads, expected)
                self.assertGreaterEqual(threads, 1)
                self.assertLessEqual(threads, 2)

        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "seg_threads.mp4")
            dst = os.path.join(tmpdir, ".proxies", "half", "seg_threads.mp4")
            _make_synthetic_mp4(src, width=192, height=128, frames=6, fps=24, with_audio=False)
            seen_threads = []
            real_add = self.media._add_video_stream

            def _spy_add_video_stream(*args, **kwargs):
                seen_threads.append(kwargs.get("threads"))
                return real_add(*args, **kwargs)

            with (
                mock.patch("h3_continuity.media.os.cpu_count", return_value=16),
                mock.patch.object(self.media, "_add_video_stream", side_effect=_spy_add_video_stream),
            ):
                self.media.transcode_proxy_video(src, dst, "half")
            self.assertEqual(seen_threads, [2])

    def test_transcode_proxy_video_audio_loop_cancellation_leaves_no_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "seg_audio_cancel.mp4")
            out_dir = os.path.join(tmpdir, ".proxies", "half")
            dst = os.path.join(out_dir, "seg_audio_cancel.mp4")
            # Keep video_frames < _CANCEL_CHECK_INTERVAL (16) so the video loop checks cancel only once (frame 0),
            # while 0.5s of 48kHz AAC yields ~24 audio frames (> 16), ensuring call #4 occurs inside the audio loop.
            _make_synthetic_mp4(src, width=192, height=128, frames=12, fps=24, with_audio=True, audio_rate=48000)

            class _AudioCancelled(RuntimeError):
                pass

            checks = {"n": 0}

            def cancel_in_audio():
                checks["n"] += 1
                if checks["n"] >= 4:
                    raise _AudioCancelled("cancelled in audio loop")

            with self.assertRaises(_AudioCancelled):
                self.media.transcode_proxy_video(src, dst, "half", check_cancel=cancel_in_audio)
            self.assertEqual(checks["n"], 4)
            self.assertFalse(os.path.exists(dst))
            self.assertEqual([f for f in os.listdir(out_dir) if f.startswith(".proxy_")], [])

    def test_transcode_proxy_video_uses_replace_with_retry_and_aborts_if_sequence_folder_missing(self) -> None:
        from h3_continuity import atomic_io

        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "seg_0001.mp4")
            _make_synthetic_mp4(src, width=192, height=128, frames=6, fps=24, with_audio=False)

            dst = os.path.join(tmpdir, ".proxies", "half", "seg_0001_abc.mp4")
            with mock.patch.object(atomic_io, "replace_with_retry", wraps=atomic_io.replace_with_retry) as spy_replace:
                self.media.transcode_proxy_video(src, dst, "half")
            self.assertEqual(spy_replace.call_count, 1)
            self.assertTrue(os.path.isfile(dst))

            missing_seq = os.path.join(tmpdir, "deleted_seq")
            missing_dst = os.path.join(missing_seq, ".proxies", "half", "seg_0001_abc.mp4")
            with self.assertRaises(FileNotFoundError):
                self.media.transcode_proxy_video(src, missing_dst, "half")
            self.assertFalse(os.path.exists(missing_seq))

    def test_transcode_proxy_video_standalone_output_dir_and_symlink_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "seg_0001.mp4")
            _make_synthetic_mp4(src, width=192, height=128, frames=6, fps=24, with_audio=False)

            # Standalone direct caller with sequence_folder=None and non-existent non-.proxies output dir
            standalone_dst = os.path.join(tmpdir, "standalone_out", "nested", "seg_0001_proxy.mp4")
            info = self.media.transcode_proxy_video(src, standalone_dst, "half")
            self.assertTrue(os.path.isfile(standalone_dst))
            self.assertEqual(info["frames"], 6)

            # Symlinked .proxies directory must be rejected before creating subdirs or writing outside
            outside_dir = os.path.join(tmpdir, "outside")
            os.makedirs(outside_dir, exist_ok=True)
            seq_dir = os.path.join(tmpdir, "seq_a")
            os.makedirs(seq_dir, exist_ok=True)
            proxies_link = os.path.join(seq_dir, ".proxies")
            try:
                os.symlink(outside_dir, proxies_link, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks not supported in this environment")
            escaped_dst = os.path.join(proxies_link, "half", "seg_0001_0123456789abcdef.mp4")
            with self.assertRaises(ValueError):
                self.media.transcode_proxy_video(src, escaped_dst, "half", sequence_folder=seq_dir)
            self.assertEqual(os.listdir(outside_dir), [])


@unittest.skipUnless(_HAS_AV and _HAS_AIOHTTP, "PyAV, numpy, and aiohttp are required for route tests")
class TimelineProxyRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        _install_minimal_stubs(self)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.seq_root = os.path.join(self.tmpdir.name, "h3_sequences")
        self.seq_folder = os.path.join(self.seq_root, "demo_seq")
        os.makedirs(self.seq_folder, exist_ok=True)
        self.seg_path = os.path.join(self.seq_folder, "seg_0001.mp4")
        _make_synthetic_mp4(self.seg_path, width=256, height=144, frames=24, fps=24, with_audio=True)

        # Import media + routes with minimal stubs for heavy optional modules if absent.
        self.media = importlib.import_module("h3_continuity.media")
        self.routes = self._load_routes_module()

        self.app = web.Application()
        self.app.router.add_get(self.routes.TIMELINE_PROXY_ROUTE, self.routes.timeline_proxy)
        self.server = TestServer(self.app)
        self.client = TestClient(self.server)
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def _load_routes_module(self):
        # Stub heavy submodules that routes.py imports at top level when ComfyUI is not present.
        added = []
        prior = {}

        def _ensure_stub(full_name: str, attrs: dict | None = None):
            if full_name in sys.modules:
                return
            try:
                importlib.import_module(full_name)
                return
            except ImportError:
                pass
            mod = types.ModuleType(full_name)
            for k, v in (attrs or {}).items():
                setattr(mod, k, v)
            sys.modules[full_name] = mod
            added.append(full_name)

        for dep in ("safetensors", "safetensors.torch", "PIL", "PIL.Image", "yaml", "jsonschema"):
            _ensure_stub(
                dep,
                {
                    "safe_open": object,
                    "save_file": object,
                    "Image": object,
                    "Draft202012Validator": lambda *_a, **_k: None,
                },
            )

        # Ensure h3_continuity.store.validate_name / sequence_dir work cleanly
        try:
            routes_mod = importlib.import_module("h3_continuity.routes")
        except ImportError:
            # Build minimal lightweight stubs for unrelated ComfyUI submodules imported by routes.py
            for sub in (
                "audio_tracks", "cast_library", "dataset_export", "diagnostics", "field_assist",
                "imported_videos", "library_service", "llm", "nodes", "project_archive",
                "project_store", "prompt_fields", "prompt_presets", "prompt_spec",
                "reference_assets", "refmods", "still_prompt_preparation", "stills",
                "story_backend", "story_bible", "story_keys", "story_templates", "story_vram",
                "story_writer", "studio_batches", "studio_db", "takes", "timeline_prepare",
                "visual_boxes", "weights_manifest",
            ):
                _ensure_stub(
                    f"h3_continuity.{sub}",
                    {
                        "RequestCancelled": type("RequestCancelled", (Exception,), {}),
                        "StudioStorageError": type("StudioStorageError", (Exception,), {}),
                        "sequences_root": lambda: self.seq_root,
                        "sequence_read_lock": lambda _folder=None: contextlib.nullcontext(),
                        "sequence_lock": lambda _folder=None: contextlib.nullcontext(),
                    },
                )
            routes_mod = importlib.import_module("h3_continuity.routes")
            added.append("h3_continuity.routes")

        def _cleanup():
            for name in reversed(added):
                sys.modules.pop(name, None)
            for name, mod in prior.items():
                sys.modules[name] = mod

        self.addCleanup(_cleanup)
        return routes_mod

    async def test_proxy_route_caches_supports_range_coalesces_and_busts_cache(self) -> None:
        real_transcode = self.media.transcode_proxy_video
        calls = []
        call_lock = threading.Lock()

        def counting_transcode(source_path, output_path, scale, **kwargs):
            with call_lock:
                calls.append((source_path, output_path, scale))
            # Small delay to ensure concurrent requests overlap inside _single_flight
            time.sleep(0.05)
            return real_transcode(source_path, output_path, scale, **kwargs)

        with (
            mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(self.media, "transcode_proxy_video", side_effect=counting_transcode),
        ):
            # 1. First GET generates and caches half proxy
            url_v1 = "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_0001.mp4&scale=half&v=take1"
            async with self.client.get(url_v1) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "video/mp4")
                self.assertIn("immutable", resp.headers.get("Cache-Control", ""))
                full_body = await resp.read()
                self.assertGreater(len(full_body), 1024)
            self.assertEqual(len(calls), 1)
            half_dir = os.path.join(self.seq_folder, ".proxies", "half")
            self.assertEqual(len(os.listdir(half_dir)), 1)

            # 2. Subsequent Range request hits cache without re-transcoding and returns HTTP 206
            async with self.client.get(url_v1, headers={"Range": "bytes=0-1023"}) as resp:
                self.assertEqual(resp.status, 206)
                self.assertIn("bytes 0-1023/", resp.headers.get("Content-Range", ""))
                chunk = await resp.read()
                self.assertEqual(len(chunk), 1024)
                self.assertEqual(chunk, full_body[:1024])
            self.assertEqual(len(calls), 1)

            # 3. Concurrent requests for uncached quarter scale coalesce via _single_flight
            url_q = "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_0001.mp4&scale=quarter&v=take1"

            async def _fetch():
                async with self.client.get(url_q) as r:
                    return r.status, len(await r.read())

            results = await asyncio.gather(_fetch(), _fetch(), _fetch(), _fetch())
            for status, size in results:
                self.assertEqual(status, 200)
                self.assertGreater(size, 512)
            # Only 1 additional transcode for all 4 concurrent requests
            self.assertEqual(len(calls), 2)

            # 4. Varying client ?v= on an unmodified source file reuses the same disk cache entry (prevents disk DoS)
            url_v2 = "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_0001.mp4&scale=half&v=take2"
            async with self.client.get(url_v2) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("immutable", resp.headers.get("Cache-Control", ""))
                await resp.read()
            self.assertEqual(len(calls), 2)
            self.assertEqual(len(os.listdir(half_dir)), 1)

            # 5. Modifying the source file's mtime/size busts the disk cache, generates a new proxy entry,
            #    and prunes the superseded proxy for the same stem and scale.
            first_half_files = os.listdir(half_dir)
            self.assertEqual(len(first_half_files), 1)
            st_before = os.stat(self.seg_path)
            os.utime(self.seg_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 5_000_000_000))
            async with self.client.get(url_v2) as resp:
                self.assertEqual(resp.status, 200)
                await resp.read()
            self.assertEqual(len(calls), 3)
            after_half_files = os.listdir(half_dir)
            self.assertEqual(len(after_half_files), 1)
            self.assertNotEqual(after_half_files[0], first_half_files[0])

    async def test_proxy_route_rejects_traversal_bad_scale_and_missing_files(self) -> None:
        with mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root):
            outside_mp4 = os.path.join(self.tmpdir.name, "outside.mp4")
            _make_synthetic_mp4(outside_mp4, width=128, height=128, frames=4, fps=24, with_audio=False)
            symlink_path = os.path.join(self.seq_folder, "escape_link.mp4")
            try:
                os.symlink(outside_mp4, symlink_path)
                has_symlink = True
            except OSError:
                has_symlink = False

            bad_requests = [
                ("/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=../seg_0001.mp4&scale=half", 400),
                ("/h3c/timeline/proxy?subfolder=h3_sequences/../other&filename=seg_0001.mp4&scale=half", 400),
                ("/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq/takes/t1&filename=seg_0001.mp4&scale=half", 400),
                ("/h3c/timeline/proxy?subfolder=other_root/demo_seq&filename=seg_0001.mp4&scale=half", 400),
                ("/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_0001.mp4&scale=full", 400),
                ("/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=manifest.json&scale=half", 400),
                ("/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=missing.mp4&scale=half", 404),
            ]
            if has_symlink:
                bad_requests.append(
                    ("/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=escape_link.mp4&scale=half", 400)
                )
            for url, expected_status in bad_requests:
                async with self.client.get(url) as resp:
                    self.assertEqual(resp.status, expected_status, f"Expected {expected_status} for {url}")

    async def test_proxy_route_truncates_long_filename_stems(self) -> None:
        long_name = ("a" * 150) + ".mp4"
        long_src = os.path.join(self.seq_folder, long_name)
        _make_synthetic_mp4(long_src, width=128, height=128, frames=4, fps=24, with_audio=False)
        with mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root):
            url = f"/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename={long_name}&scale=half"
            async with self.client.get(url) as resp:
                self.assertEqual(resp.status, 200)
                await resp.read()
        half_dir = os.path.join(self.seq_folder, ".proxies", "half")
        cached_files = os.listdir(half_dir)
        self.assertEqual(len(cached_files), 1)
        # 64-char capped stem + "_" + 16-char digest + ".mp4" = 85 chars max
        self.assertLessEqual(len(cached_files[0]), 85)

    async def test_proxy_route_corrupt_mp4_returns_500_without_temp_files(self) -> None:
        bad_src = os.path.join(self.seq_folder, "corrupt_seg.mp4")
        with open(bad_src, "wb") as f:
            f.write(b"not a valid mp4 payload")
        with mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root):
            url = "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=corrupt_seg.mp4&scale=half"
            async with self.client.get(url) as resp:
                self.assertEqual(resp.status, 500)
                payload = await resp.json()
                self.assertFalse(payload.get("ok"))
                self.assertTrue(payload.get("error"))
        half_dir = os.path.join(self.seq_folder, ".proxies", "half")
        if os.path.isdir(half_dir):
            self.assertEqual([f for f in os.listdir(half_dir) if f.startswith(".proxy_")], [])
            self.assertEqual([f for f in os.listdir(half_dir) if f.startswith("corrupt_seg")], [])

    def test_delivery_profiles_remain_full_resolution(self) -> None:
        from h3_continuity import delivery
        for profile_id, profile in delivery.DELIVERY_PROFILES.items():
            self.assertNotIn("proxy", profile_id.lower())
            self.assertNotIn("scale", profile)

    async def test_proxy_executor_saturation_does_not_block_sequence_executor(self) -> None:
        proxy_workers = self.routes._PROXY_EXECUTOR._max_workers
        started = threading.Event()
        release = threading.Event()
        active_count = 0
        count_lock = threading.Lock()
        real_transcode = self.media.transcode_proxy_video

        seg_paths = []
        for idx in range(proxy_workers):
            p = os.path.join(self.seq_folder, f"sat_{idx}.mp4")
            _make_synthetic_mp4(p, width=128, height=128, frames=4, fps=24, with_audio=False)
            seg_paths.append(os.path.basename(p))

        def blocking_transcode(source_path, output_path, scale, **kwargs):
            nonlocal active_count
            with count_lock:
                active_count += 1
                if active_count >= proxy_workers:
                    started.set()
            release.wait(timeout=5.0)
            return real_transcode(source_path, output_path, scale, **kwargs)

        with (
            mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(self.media, "transcode_proxy_video", side_effect=blocking_transcode),
        ):
            proxy_tasks = [
                asyncio.create_task(
                    self.client.get(f"/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename={name}&scale=half")
                )
                for name in seg_paths
            ]
            try:
                # Wait until all _PROXY_EXECUTOR workers are occupied
                deadline = time.monotonic() + 5.0
                while not started.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(0.01)
                self.assertTrue(started.is_set(), "Expected _PROXY_EXECUTOR workers to saturate")

                # A task submitted to _SEQUENCE_EXECUTOR must finish immediately while _PROXY_EXECUTOR is blocked
                t0 = time.monotonic()
                seq_result = await asyncio.wait_for(
                    self.routes._run(self.routes._SEQUENCE_EXECUTOR, lambda: "seq-ok"),
                    timeout=1.0,
                )
                elapsed = time.monotonic() - t0
                self.assertEqual(seq_result, "seq-ok")
                self.assertLess(elapsed, 0.5)
            finally:
                release.set()
                responses = await asyncio.gather(*proxy_tasks)
                for resp in responses:
                    self.assertEqual(resp.status, 200)
                    await resp.read()
                    resp.release()

        # Verify _shutdown_executors also shuts down _PROXY_EXECUTOR
        fake_seq = mock.MagicMock()
        fake_fast = mock.MagicMock()
        fake_proxy = mock.MagicMock()
        with (
            mock.patch.object(self.routes, "_SEQUENCE_EXECUTOR", fake_seq),
            mock.patch.object(self.routes, "_FAST_EXECUTOR", fake_fast),
            mock.patch.object(self.routes, "_PROXY_EXECUTOR", fake_proxy),
        ):
            self.routes._shutdown_executors(wait=False)
        fake_seq.shutdown.assert_called_once_with(wait=False)
        fake_fast.shutdown.assert_called_once_with(wait=False)
        fake_proxy.shutdown.assert_called_once_with(wait=False)

    async def test_proxy_transcode_tracks_busy_and_serializes_with_folder_deletion(self) -> None:
        # Lightweight RW lock matching nodes._SequenceRWLock semantics
        class _RWLock:
            def __init__(self):
                self._cond = threading.Condition()
                self._readers = 0
                self._writer = False

            @contextlib.contextmanager
            def read_context(self):
                with self._cond:
                    while self._writer:
                        self._cond.wait()
                    self._readers += 1
                try:
                    yield
                finally:
                    with self._cond:
                        self._readers -= 1
                        if self._readers == 0:
                            self._cond.notify_all()

            @contextlib.contextmanager
            def write_context(self):
                with self._cond:
                    while self._writer or self._readers > 0:
                        self._cond.wait()
                    self._writer = True
                try:
                    yield
                finally:
                    with self._cond:
                        self._writer = False
                        self._cond.notify_all()

        rw = _RWLock()
        entered = threading.Event()
        release = threading.Event()
        real_transcode = self.media.transcode_proxy_video

        def pausing_transcode(source_path, output_path, scale, **kwargs):
            entered.set()
            release.wait(timeout=5.0)
            return real_transcode(source_path, output_path, scale, **kwargs)

        with (
            mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(self.routes.continuity, "sequence_read_lock", side_effect=lambda _f: rw.read_context()),
            mock.patch.object(self.media, "transcode_proxy_video", side_effect=pausing_transcode),
        ):
            self.assertFalse(self.routes.has_active_proxy_transcode(self.seq_folder))
            url = "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_0001.mp4&scale=half"
            req_task = asyncio.create_task(self.client.get(url))

            deadline = time.monotonic() + 5.0
            while not entered.is_set() and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            self.assertTrue(entered.is_set())
            self.assertTrue(self.routes.has_active_proxy_transcode(self.seq_folder))

            # Simulate delete_project acquiring exclusive sequence_lock(folder)
            delete_acquired = threading.Event()

            def _delete_under_lock():
                with rw.write_context():
                    delete_acquired.set()
                    shutil.rmtree(self.seq_folder)

            del_thread = threading.Thread(target=_delete_under_lock)
            del_thread.start()
            await asyncio.sleep(0.05)
            # Deletion must wait while proxy transcode holds sequence_read_lock
            self.assertFalse(delete_acquired.is_set())

            release.set()
            resp = await req_task
            # Either 200 (FileResponse opened before rmtree) or 404 (rmtree ran right after read lock released)
            self.assertIn(resp.status, (200, 404))
            await resp.read()
            resp.release()

            del_thread.join(timeout=5.0)
            self.assertTrue(delete_acquired.is_set())
            self.assertFalse(self.routes.has_active_proxy_transcode(self.seq_folder))
            self.assertFalse(os.path.exists(self.seq_folder))

            # Subsequent proxy request after deletion returns 404 and never recreates the folder
            async with self.client.get(url) as resp2:
                self.assertEqual(resp2.status, 404)
            self.assertFalse(os.path.exists(self.seq_folder))

    async def test_proxy_stale_pruning_and_lru_eviction_respect_sibling_stems_and_inflight(self) -> None:
        seg1 = os.path.join(self.seq_folder, "seg_1.mp4")
        seg1_alt = os.path.join(self.seq_folder, "seg_1_alt.mp4")
        seg2 = os.path.join(self.seq_folder, "seg_2.mp4")
        for p in (seg1, seg1_alt, seg2):
            _make_synthetic_mp4(p, width=192, height=128, frames=12, fps=24, with_audio=False)

        half_dir = os.path.join(self.seq_folder, ".proxies", "half")
        with mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root):
            # 1. Generate proxies for seg_1 and seg_1_alt
            for name in ("seg_1.mp4", "seg_1_alt.mp4"):
                async with self.client.get(
                    f"/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename={name}&scale=half"
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    await resp.read()

            files_before = sorted(os.listdir(half_dir))
            self.assertEqual(len(files_before), 2)
            seg1_old = [f for f in files_before if f.startswith("seg_1_") and not f.startswith("seg_1_alt_")][0]
            seg1_alt_file = [f for f in files_before if f.startswith("seg_1_alt_")][0]

            # 2. Re-render seg_1 (bump mtime): old seg_1 proxy is pruned, sibling seg_1_alt is preserved
            st = os.stat(seg1)
            os.utime(seg1, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            async with self.client.get(
                "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_1.mp4&scale=half"
            ) as resp:
                self.assertEqual(resp.status, 200)
                await resp.read()

            files_after_rerender = sorted(os.listdir(half_dir))
            self.assertEqual(len(files_after_rerender), 2)
            self.assertNotIn(seg1_old, files_after_rerender)
            self.assertIn(seg1_alt_file, files_after_rerender)
            seg1_new = [f for f in files_after_rerender if f != seg1_alt_file][0]

            # 3. Set explicit mtimes so seg_1_alt is newest initially, then touch seg_1 via cache hit
            seg1_new_path = os.path.join(half_dir, seg1_new)
            seg1_alt_path = os.path.join(half_dir, seg1_alt_file)
            now_ns = time.time_ns()
            os.utime(seg1_new_path, ns=(now_ns - 20_000_000_000, now_ns - 20_000_000_000))
            os.utime(seg1_alt_path, ns=(now_ns - 10_000_000_000, now_ns - 10_000_000_000))

            # Cache hit on seg_1 refreshes its mtime so seg_1_alt becomes least-recently-used
            async with self.client.get(
                "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_1.mp4&scale=half"
            ) as resp:
                self.assertEqual(resp.status, 200)
                await resp.read()

            # Cap at ~2.2x one proxy file so adding seg_2 forces eviction of the single LRU file (seg_1_alt)
            one_size = os.path.getsize(seg1_new_path)
            cap = int(one_size * 2.2)
            with mock.patch.object(self.routes, "_PROXY_CACHE_MAX_BYTES", cap):
                async with self.client.get(
                    "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_2.mp4&scale=half"
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    await resp.read()

            files_after_lru = set(os.listdir(half_dir))
            self.assertNotIn(seg1_alt_file, files_after_lru)
            self.assertIn(seg1_new, files_after_lru)
            self.assertEqual(len(files_after_lru), 2)

            # 4. In-flight protection: an active proxy path must not be evicted even under a 1-byte cap
            folder_key, cache_key = self.routes._begin_proxy_transcode(self.seq_folder, seg1_new_path)
            try:
                self.routes._prune_proxy_cache(self.seq_folder, "half", "seg_2", keep_path=None, max_bytes=1)
                self.assertTrue(os.path.isfile(seg1_new_path))
            finally:
                self.routes._end_proxy_transcode(folder_key, cache_key)

    async def test_prune_proxy_cache_rejects_symlinks_and_junctions(self) -> None:
        outside_dir = os.path.join(self.tmpdir.name, "outside_target")
        os.makedirs(outside_dir, exist_ok=True)
        outside_matching = os.path.join(outside_dir, "seg_1_0123456789abcdef.mp4")
        outside_other = os.path.join(outside_dir, "other_0123456789abcdef.mp4")
        with open(outside_matching, "wb") as f:
            f.write(b"x" * 2048)
        with open(outside_other, "wb") as f:
            f.write(b"y" * 2048)

        # (a) Symlinked .proxies root
        seq_a = os.path.join(self.seq_root, "seq_link_root")
        os.makedirs(seq_a, exist_ok=True)
        try:
            os.symlink(outside_dir, os.path.join(seq_a, ".proxies"), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks not supported in this environment")
        self.routes._prune_proxy_cache(seq_a, "half", "seg_1", keep_path=None, max_bytes=1)
        self.assertTrue(os.path.isfile(outside_matching))
        self.assertTrue(os.path.isfile(outside_other))

        # (b) Symlinked .proxies/<scale> dir + symlinked file + symlinked subdir inside .proxies
        seq_b = os.path.join(self.seq_root, "seq_link_scale")
        proxies_b = os.path.join(seq_b, ".proxies")
        quarter_b = os.path.join(proxies_b, "quarter")
        os.makedirs(quarter_b, exist_ok=True)
        os.symlink(outside_dir, os.path.join(proxies_b, "half"), target_is_directory=True)
        os.symlink(outside_dir, os.path.join(proxies_b, "escaped_sub"), target_is_directory=True)
        file_link_match = os.path.join(quarter_b, "seg_1_fedcba9876543210.mp4")
        file_link_lru = os.path.join(quarter_b, "other_fedcba9876543210.mp4")
        os.symlink(outside_matching, file_link_match)
        os.symlink(outside_other, file_link_lru)

        self.routes._prune_proxy_cache(seq_b, "half", "seg_1", keep_path=None, max_bytes=1)
        self.routes._prune_proxy_cache(seq_b, "quarter", "seg_1", keep_path=None, max_bytes=1)
        self.assertTrue(os.path.isfile(outside_matching))
        self.assertTrue(os.path.isfile(outside_other))
        self.assertTrue(os.path.islink(file_link_match))
        self.assertTrue(os.path.islink(file_link_lru))

        # (c) Simulated Windows NTFS junction on a real directory (via os.path.isjunction)
        seq_c = os.path.join(self.seq_root, "seq_junction")
        half_c = os.path.join(seq_c, ".proxies", "half")
        os.makedirs(half_c, exist_ok=True)
        junction_file = os.path.join(half_c, "seg_1_0123456789abcdef.mp4")
        with open(junction_file, "wb") as f:
            f.write(b"z" * 2048)

        real_isjunction = getattr(os.path, "isjunction", lambda _p: False)
        with mock.patch.object(
            os.path,
            "isjunction",
            side_effect=lambda p: os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(half_c))
            or real_isjunction(p),
            create=True,
        ):
            self.routes._prune_proxy_cache(seq_c, "half", "seg_1", keep_path=None, max_bytes=1)
        self.assertTrue(os.path.isfile(junction_file))

        # (d) Route defense-in-depth rejects symlinked .proxies dir without writing outside
        os.symlink(outside_dir, os.path.join(self.seq_folder, ".proxies"), target_is_directory=True)
        with mock.patch.object(self.routes.continuity, "sequences_root", return_value=self.seq_root):
            async with self.client.get(
                "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_0001.mp4&scale=half"
            ) as resp:
                self.assertEqual(resp.status, 500)
                payload = await resp.json()
                self.assertFalse(payload["ok"])
        self.assertEqual(sorted(os.listdir(outside_dir)), sorted(["seg_1_0123456789abcdef.mp4", "other_0123456789abcdef.mp4"]))

    async def test_prune_proxy_cache_preserves_temp_files_and_skips_permission_error(self) -> None:
        half_dir = os.path.join(self.seq_folder, ".proxies", "half")
        os.makedirs(half_dir, exist_ok=True)

        temp_file = os.path.join(half_dir, ".proxy_inprogress_abc123.mp4")
        oldest_file = os.path.join(half_dir, "seg_a_0000000000000001.mp4")
        middle_file = os.path.join(half_dir, "seg_b_0000000000000002.mp4")
        newest_file = os.path.join(half_dir, "seg_c_0000000000000003.mp4")

        for path, size in ((temp_file, 4096), (oldest_file, 1000), (middle_file, 1000), (newest_file, 1000)):
            with open(path, "wb") as f:
                f.write(b"0" * size)

        now_ns = time.time_ns()
        os.utime(temp_file, ns=(now_ns - 40_000_000_000, now_ns - 40_000_000_000))
        os.utime(oldest_file, ns=(now_ns - 30_000_000_000, now_ns - 30_000_000_000))
        os.utime(middle_file, ns=(now_ns - 20_000_000_000, now_ns - 20_000_000_000))
        os.utime(newest_file, ns=(now_ns - 10_000_000_000, now_ns - 10_000_000_000))

        real_remove = os.remove

        def _remove_with_windows_lock(path):
            if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(oldest_file)):
                raise PermissionError(13, "The process cannot access the file because it is being used by another process", path)
            return real_remove(path)

        # Cap at 2000 bytes: total non-temp is 3000 bytes.
        # oldest_file raises PermissionError and is skipped; middle_file is evicted instead to reach <= 2000 bytes.
        # temp_file (.proxy_*.mp4) is ignored and preserved.
        with mock.patch("os.remove", side_effect=_remove_with_windows_lock):
            self.routes._prune_proxy_cache(self.seq_folder, "half", "seg_z", keep_path=newest_file, max_bytes=2000)

        self.assertTrue(os.path.isfile(temp_file))
        self.assertTrue(os.path.isfile(oldest_file))
        self.assertFalse(os.path.exists(middle_file))
        self.assertTrue(os.path.isfile(newest_file))

    async def test_sequence_read_lock_matches_sequence_lock_when_sequences_root_is_symlink(self) -> None:
        link_root = os.path.join(self.tmpdir.name, "h3_sequences_symlink")
        try:
            os.symlink(self.seq_root, link_root, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks not supported in this environment")

        # Reproduce nodes._rw_lock keying: normcase(abspath(folder)) — NOT realpath
        class _RWLock:
            def __init__(self):
                self._cond = threading.Condition()
                self._readers = 0
                self._writer = False

            @contextlib.contextmanager
            def read_context(self):
                with self._cond:
                    while self._writer:
                        self._cond.wait()
                    self._readers += 1
                try:
                    yield
                finally:
                    with self._cond:
                        self._readers -= 1
                        if self._readers == 0:
                            self._cond.notify_all()

            @contextlib.contextmanager
            def write_context(self):
                with self._cond:
                    while self._writer or self._readers > 0:
                        self._cond.wait()
                    self._writer = True
                try:
                    yield
                finally:
                    with self._cond:
                        self._writer = False
                        self._cond.notify_all()

        locks: dict[str, _RWLock] = {}
        locks_guard = threading.Lock()
        observed_read_folders: list[str] = []

        def _rw_lock(folder):
            key = os.path.normcase(os.path.abspath(os.fspath(folder)))
            with locks_guard:
                lock = locks.get(key)
                if lock is None:
                    lock = _RWLock()
                    locks[key] = lock
                return lock

        def _read_lock(folder):
            observed_read_folders.append(folder)
            return _rw_lock(folder).read_context()

        entered = threading.Event()
        release = threading.Event()
        real_transcode = self.media.transcode_proxy_video

        def _pausing_transcode(source_path, output_path, scale, **kwargs):
            entered.set()
            release.wait(timeout=5.0)
            return real_transcode(source_path, output_path, scale, **kwargs)

        expected_writer_folder = self.routes.store.sequence_dir(link_root, "demo_seq")
        self.assertNotEqual(
            os.path.normcase(os.path.abspath(expected_writer_folder)),
            os.path.normcase(os.path.realpath(expected_writer_folder)),
        )

        with (
            mock.patch.object(self.routes.continuity, "sequences_root", return_value=link_root),
            mock.patch.object(self.routes.continuity, "sequence_read_lock", side_effect=_read_lock),
            mock.patch.object(self.media, "transcode_proxy_video", side_effect=_pausing_transcode),
        ):
            url = "/h3c/timeline/proxy?subfolder=h3_sequences/demo_seq&filename=seg_0001.mp4&scale=half"
            req_task = asyncio.create_task(self.client.get(url))

            deadline = time.monotonic() + 5.0
            while not entered.is_set() and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            self.assertTrue(entered.is_set())

            writer_acquired = threading.Event()

            def _writer():
                with _rw_lock(expected_writer_folder).write_context():
                    writer_acquired.set()

            writer_thread = threading.Thread(target=_writer)
            writer_thread.start()
            await asyncio.sleep(0.05)
            # Writer using store.sequence_dir(sequences_root(), seq_name) must block on the SAME lock key
            self.assertFalse(writer_acquired.is_set())

            release.set()
            resp = await req_task
            self.assertEqual(resp.status, 200)
            await resp.read()
            resp.release()

            writer_thread.join(timeout=5.0)
            self.assertTrue(writer_acquired.is_set())

        self.assertTrue(observed_read_folders)
        expected_key = os.path.normcase(os.path.abspath(expected_writer_folder))
        for seen in observed_read_folders:
            self.assertEqual(os.path.normcase(os.path.abspath(seen)), expected_key)
        self.assertEqual(list(locks.keys()), [expected_key])


class ProxyBusyAndDuplicateTests(unittest.TestCase):
    def test_takes_busy_reflects_active_proxy_transcode(self) -> None:
        _install_minimal_stubs(self)
        added = []

        def _stub(name: str, attrs: dict):
            if name not in sys.modules:
                mod = types.ModuleType(name)
                for k, v in attrs.items():
                    setattr(mod, k, v)
                sys.modules[name] = mod
                added.append(name)

        for sub in ("bridges", "layers", "replacement", "timeline", "timeline_node"):
            _stub(f"h3_continuity.{sub}", {})
        _stub(
            "h3_continuity.nodes",
            {
                "has_active_video_build": lambda _f: False,
                "sequences_root": lambda: tempfile.gettempdir(),
                "_same_folder": lambda a, b: os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b)),
            },
        )
        _stub(
            "h3_continuity.studio_batches",
            {
                "has_active_batch": lambda _f: False,
                "has_active_draft_build": lambda _f: False,
            },
        )
        _stub(
            "h3_continuity.delivery_queue",
            {
                "has_active_job": lambda _f: False,
            },
        )
        self.addCleanup(lambda: [sys.modules.pop(n, None) for n in reversed(added)])

        takes_mod = importlib.import_module("h3_continuity.takes")
        fake_routes = types.ModuleType("h3_continuity.routes")
        active = {"busy": False}
        fake_routes.has_active_proxy_transcode = lambda folder: active["busy"] and folder == "/seq/demo"

        with (
            mock.patch.dict(sys.modules, {"h3_continuity.routes": fake_routes}),
            mock.patch.object(takes_mod, "_queue", return_value=([], [])),
            mock.patch.object(takes_mod.continuity, "has_active_video_build", return_value=False),
        ):
            self.assertFalse(takes_mod.busy("/seq/demo"))
            active["busy"] = True
            self.assertTrue(takes_mod.busy("/seq/demo"))
            self.assertFalse(takes_mod.busy("/seq/other"))

    def test_duplicate_project_excludes_proxies_directory(self) -> None:
        _install_minimal_stubs(self)
        added = []

        def _stub(name: str, attrs: dict):
            if name not in sys.modules:
                mod = types.ModuleType(name)
                for k, v in attrs.items():
                    setattr(mod, k, v)
                sys.modules[name] = mod
                added.append(name)

        for sub in ("nodes", "project_archive", "prompt_spec", "studio_db", "takes", "tracks"):
            _stub(f"h3_continuity.{sub}", {})
        self.addCleanup(lambda: [sys.modules.pop(n, None) for n in reversed(added)])

        ps = importlib.import_module("h3_continuity.project_store")

        with tempfile.TemporaryDirectory() as tmpdir:
            seq_root = os.path.join(tmpdir, "h3_sequences")
            src_folder = os.path.join(seq_root, "src_seq")
            os.makedirs(os.path.join(src_folder, ".proxies", "half"), exist_ok=True)
            os.makedirs(os.path.join(src_folder, ".latent_cache"), exist_ok=True)
            with open(os.path.join(src_folder, "seg_0001.mp4"), "wb") as f:
                f.write(b"media-bytes")
            with open(os.path.join(src_folder, ".proxies", "half", "seg_0001_0123456789abcdef.mp4"), "wb") as f:
                f.write(b"proxy-bytes")
            with open(os.path.join(src_folder, ".latent_cache", "entry.bin"), "wb") as f:
                f.write(b"cache-bytes")

            source_doc = {"id": "proj_1", "title": "Original", "sequence": "src_seq", "timeline": {}, "revision": 1}
            created = {}

            def _fake_save(*args, **kwargs):
                created["args"] = args
                created["kwargs"] = kwargs
                return {"id": kwargs.get("project_id") or (args[0] if args else "copy_id"), "revision": 1}

            with (
                mock.patch.object(ps, "load_current", return_value=source_doc),
                mock.patch.object(ps, "_unique_sequence_name", return_value="src_seq_copy"),
                mock.patch.object(ps.nodes, "sequences_root", return_value=seq_root, create=True),
                mock.patch.object(ps.nodes, "sequence_lock", side_effect=lambda _f: contextlib.nullcontext(), create=True),
                mock.patch.object(ps.takes, "busy", return_value=False, create=True),
                mock.patch.object(ps.studio_db, "meta_get", return_value={}, create=True),
                mock.patch.object(ps.studio_db, "DEFAULT_FOLDER", "default", create=True),
                mock.patch.object(ps, "save_current", side_effect=_fake_save),
                mock.patch.object(ps, "_notify_project_updated", return_value=None),
            ):
                ps.duplicate_project("proj_1")

            dst_folder = os.path.join(seq_root, "src_seq_copy")
            self.assertTrue(os.path.isfile(os.path.join(dst_folder, "seg_0001.mp4")))
            self.assertFalse(os.path.exists(os.path.join(dst_folder, ".proxies")))
            self.assertFalse(os.path.exists(os.path.join(dst_folder, ".latent_cache")))


if __name__ == "__main__":
    unittest.main()
