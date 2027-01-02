"""Unit tests for on-demand cached proxy transcoding and GET /h3c/timeline/proxy."""

from __future__ import annotations

import asyncio
import importlib
import os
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

            # 5. Modifying the source file's mtime/size busts the disk cache and generates a new proxy entry
            st_before = os.stat(self.seg_path)
            os.utime(self.seg_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 5_000_000_000))
            async with self.client.get(url_v2) as resp:
                self.assertEqual(resp.status, 200)
                await resp.read()
            self.assertEqual(len(calls), 3)
            self.assertEqual(len(os.listdir(half_dir)), 2)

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


if __name__ == "__main__":
    unittest.main()
