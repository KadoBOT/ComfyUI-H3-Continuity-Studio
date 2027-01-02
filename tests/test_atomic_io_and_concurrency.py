"""Unit and concurrency tests for shared atomic file staging, locking, extension cache/config isolation, and executor lifecycle."""

import asyncio
import atexit
import importlib
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image


def _ensure_optional_stubs():
    """Install lightweight stubs only when ComfyUI / ML / aiohttp dependencies are unavailable."""
    installed = {}

    def _add(name, mod):
        if name not in sys.modules:
            sys.modules[name] = mod
            installed[name] = mod

    try:
        import numpy  # noqa: F401
    except ImportError:
        np_stub = types.ModuleType("numpy")
        np_stub.uint8 = "uint8"
        np_stub.float32 = "float32"
        np_stub.ndarray = type("ndarray", (), {})
        np_stub.array = lambda x, dtype=None: x
        np_stub.asarray = lambda x, dtype=None: x
        _add("numpy", np_stub)

    try:
        import torch  # noqa: F401
    except ImportError:
        torch_stub = types.ModuleType("torch")
        torch_stub.__path__ = []
        torch_stub.uint8 = "uint8"
        torch_stub.float32 = "float32"
        torch_stub.Tensor = type("Tensor", (), {})
        torch_stub.tensor = lambda *a, **kw: None
        torch_stub.from_numpy = lambda x: x
        torch_stub.empty = lambda *a, **kw: None
        torch_stub.zeros = lambda *a, **kw: None
        torch_nn = types.ModuleType("torch.nn")
        torch_nn.__path__ = []
        torch_nn_f = types.ModuleType("torch.nn.functional")
        torch_nn.functional = torch_nn_f
        torch_stub.nn = torch_nn
        _add("torch", torch_stub)
        _add("torch.nn", torch_nn)
        _add("torch.nn.functional", torch_nn_f)

    try:
        import safetensors  # noqa: F401
    except ImportError:
        st_stub = types.ModuleType("safetensors")
        st_stub.SafetensorError = type("SafetensorError", (Exception,), {})
        st_stub.safe_open = lambda *a, **kw: None
        st_torch = types.ModuleType("safetensors.torch")
        st_torch.save_file = lambda tensors, path, metadata=None: Path(path).write_bytes(b"safetensors")
        st_stub.torch = st_torch
        _add("safetensors", st_stub)
        _add("safetensors.torch", st_torch)

    try:
        import folder_paths  # noqa: F401
    except ImportError:
        folder_paths = types.ModuleType("folder_paths")
        _add("folder_paths", folder_paths)
    for _attr, _default in (
        ("get_output_directory", lambda: tempfile.gettempdir()),
        ("get_temp_directory", lambda: tempfile.gettempdir()),
        ("get_input_directory", lambda: tempfile.gettempdir()),
        ("get_user_directory", lambda: tempfile.gettempdir()),
        ("get_system_user_directory", lambda name="system": os.path.join(tempfile.gettempdir(), name)),
        ("get_directory_by_type", lambda kind: tempfile.gettempdir()),
    ):
        if not hasattr(folder_paths, _attr):
            setattr(folder_paths, _attr, _default)

    try:
        from comfy_api.latest import io as _comfy_io  # noqa: F401
    except ImportError:
        comfy_api = types.ModuleType("comfy_api")
        comfy_latest = types.ModuleType("comfy_api.latest")
        comfy_io = types.ModuleType("comfy_api.latest.io")
        comfy_ui = types.ModuleType("comfy_api.latest.ui")

        class _DummyInput:
            def __init__(self, *a, **kw):
                pass

            @classmethod
            def Input(cls, *a, **kw):
                return cls(*a, **kw)

            @classmethod
            def Output(cls, *a, **kw):
                return cls(*a, **kw)

        class _ComfyNode:
            pass

        class _NodeOutput(tuple):
            def __new__(cls, *args, **kwargs):
                return super().__new__(cls, args)

        comfy_io.ComfyNode = _ComfyNode
        comfy_io.NodeOutput = _NodeOutput
        comfy_io.Schema = lambda **kw: kw
        comfy_io.Custom = lambda name: _DummyInput
        comfy_io.String = _DummyInput
        comfy_io.Int = _DummyInput
        comfy_io.Float = _DummyInput
        comfy_io.Boolean = _DummyInput
        comfy_io.Combo = _DummyInput
        comfy_io.Image = _DummyInput
        comfy_io.Audio = _DummyInput
        comfy_io.Latent = _DummyInput
        comfy_io.Model = _DummyInput
        comfy_io.Conditioning = _DummyInput
        comfy_io.Vae = _DummyInput
        comfy_io.AnyType = _DummyInput
        comfy_latest.io = comfy_io
        comfy_latest.ui = comfy_ui
        comfy_latest.__path__ = []
        comfy_api.latest = comfy_latest
        comfy_api.__path__ = []
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        input_impl.__path__ = []
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
        video_types.set_video_color_properties = lambda *a, **kw: None
        video_types.video_stream_color_space = lambda *a, **kw: "sRGB"
        input_impl.video_types = video_types
        comfy_latest._input_impl = input_impl
        _add("comfy_api", comfy_api)
        _add("comfy_api.latest", comfy_latest)
        _add("comfy_api.latest.io", comfy_io)
        _add("comfy_api.latest.ui", comfy_ui)
        _add("comfy_api.latest._input_impl", input_impl)
        _add("comfy_api.latest._input_impl.video_types", video_types)

    try:
        from comfy_execution.graph_utils import ExecutionBlocker, is_link  # noqa: F401
    except ImportError:
        comfy_exec = types.ModuleType("comfy_execution")
        graph_utils = types.ModuleType("comfy_execution.graph_utils")
        graph_utils.ExecutionBlocker = type("ExecutionBlocker", (), {"__init__": lambda self, *a, **kw: None})
        graph_utils.is_link = lambda v: isinstance(v, list) and len(v) == 2
        comfy_exec.graph_utils = graph_utils
        _add("comfy_execution", comfy_exec)
        _add("comfy_execution.graph_utils", graph_utils)

    try:
        import comfy_extras.nodes_audio  # noqa: F401
    except ImportError:
        comfy_extras = types.ModuleType("comfy_extras")
        comfy_extras.__path__ = []
        nodes_audio = types.ModuleType("comfy_extras.nodes_audio")
        nodes_audio.load = lambda *a, **kw: None
        comfy_extras.nodes_audio = nodes_audio
        _add("comfy_extras", comfy_extras)
        _add("comfy_extras.nodes_audio", nodes_audio)

    try:
        import comfy  # noqa: F401
    except ImportError:
        comfy_pkg = types.ModuleType("comfy")
        comfy_pkg.__path__ = []
        mm = types.ModuleType("comfy.model_management")
        nt = types.ModuleType("comfy.nested_tensor")
        nt.NestedTensor = type("NestedTensor", (), {"__init__": lambda self, *a, **kw: None})
        cu = types.ModuleType("comfy.utils")
        comfy_pkg.model_management = mm
        comfy_pkg.nested_tensor = nt
        comfy_pkg.utils = cu
        _add("comfy", comfy_pkg)
        _add("comfy.model_management", mm)
        _add("comfy.nested_tensor", nt)
        _add("comfy.utils", cu)

    try:
        import server  # noqa: F401
    except ImportError:
        server_mod = types.ModuleType("server")
        server_mod.PromptServer = type("PromptServer", (), {"instance": None})
        _add("server", server_mod)

    try:
        import yaml  # noqa: F401
    except ImportError:
        yaml_stub = types.ModuleType("yaml")
        yaml_stub.safe_load = lambda s: {}
        yaml_stub.safe_dump = lambda d: ""
        _add("yaml", yaml_stub)

    try:
        import jsonschema  # noqa: F401
    except ImportError:
        js_stub = types.ModuleType("jsonschema")
        js_stub.Draft202012Validator = type("Draft202012Validator", (), {"__init__": lambda self, *a, **kw: None})
        _add("jsonschema", js_stub)

    try:
        import aiohttp  # noqa: F401
    except ImportError:
        aiohttp_stub = types.ModuleType("aiohttp")
        web_stub = types.ModuleType("aiohttp.web")

        class _RouteTableDef:
            def __init__(self):
                self.registered = []

            def _add(self, method, path):
                def decorator(fn):
                    self.registered.append((method, path, fn))
                    return fn
                return decorator

            def get(self, path):
                return self._add("GET", path)

            def post(self, path):
                return self._add("POST", path)

            def delete(self, path):
                return self._add("DELETE", path)

            def patch(self, path):
                return self._add("PATCH", path)

            def put(self, path):
                return self._add("PUT", path)

        class _Application:
            def __init__(self):
                self.on_startup = []
                self.on_cleanup = []

            async def cleanup(self):
                for cb in list(self.on_cleanup):
                    await cb(self)

        web_stub.RouteTableDef = _RouteTableDef
        web_stub.Application = _Application
        web_stub.json_response = lambda data, status=200: (status, data)
        web_stub.Response = lambda **kw: kw
        web_stub.FileResponse = lambda path, **kw: (path, kw)
        aiohttp_stub.ClientError = type("ClientError", (Exception,), {})
        aiohttp_stub.web = web_stub
        _add("aiohttp", aiohttp_stub)
        _add("aiohttp.web", web_stub)

    return installed


_STUBS = _ensure_optional_stubs()


def tearDownModule():
    for name in list(_STUBS):
        sys.modules.pop(name, None)

from h3_continuity import (  # noqa: E402
    atomic_io,
    box_checks,
    disk_cache,
    media,
    nodes,
    partial_video,
    routes,
    scene_map,
    store,
    story_keys,
    takes,
    windows,
)
from h3_continuity.extensions import (  # noqa: E402
    context as ext_context,
    installer as ext_installer,
    loader as ext_loader,
    pipeline as ext_pipeline,
    registry as ext_registry,
)


class _FakeTensor:
    """Minimal tensor-like object for tests when torch is stubbed."""

    def __init__(self, count=10):
        self.shape = (count, 4, 4, 3)
        self.ndim = 4

    def __getitem__(self, item):
        if isinstance(item, slice):
            start, stop, step = item.indices(self.shape[0])
            return _FakeTensor(max(0, len(range(start, stop, step))))
        if isinstance(item, int):
            return _FakeTensor(1)
        return self

    def clamp(self, *a, **kw):
        return self

    def __mul__(self, other):
        return self

    def round(self):
        return self

    def to(self, *a, **kw):
        return self

    def float(self):
        return self

    def cpu(self):
        return self

    def contiguous(self):
        return self

    def numpy(self):
        return Image.new("RGB", (4, 4), (10, 20, 30))


class AtomicIOAndWritersTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-atomic-test-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _assert_no_temps(self, directory):
        leftovers = [name for name in os.listdir(directory) if ".tmp" in name]
        self.assertEqual(leftovers, [], f"Unexpected leftover temp files in {directory}: {leftovers}")

    def test_atomic_write_json_fsync_retry_and_failure_cleanup(self):
        dst = os.path.join(self.root, "data.json")
        atomic_io.atomic_write_json(dst, {"ok": 1})
        self.assertEqual(json.loads(Path(dst).read_text(encoding="utf-8")), {"ok": 1})
        self._assert_no_temps(self.root)

        # Transient PermissionError retries and succeeds
        real_replace = os.replace
        calls = {"count": 0}

        def flaky_replace(src, target):
            calls["count"] += 1
            if calls["count"] < 3:
                raise PermissionError("file busy")
            return real_replace(src, target)

        with mock.patch.object(os, "replace", side_effect=flaky_replace), \
                mock.patch.object(time, "sleep"):
            atomic_io.atomic_write_json(dst, {"ok": 2})
        self.assertEqual(calls["count"], 3)
        self.assertEqual(json.loads(Path(dst).read_text(encoding="utf-8")), {"ok": 2})
        self._assert_no_temps(self.root)

        # Simulated failure during json.dump leaves existing file intact and removes temp file
        with mock.patch.object(json, "dump", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                atomic_io.atomic_write_json(dst, {"ok": 3})
        self.assertEqual(json.loads(Path(dst).read_text(encoding="utf-8")), {"ok": 2})
        self._assert_no_temps(self.root)

    def test_segment_and_overlap_mp4_write_failures_preserve_existing_and_clean_temps(self):
        seg_path = os.path.join(self.root, "seg_0001.mp4")
        overlap_path = os.path.join(self.root, "seg_0001_overlap.mp4")
        Path(seg_path).write_bytes(b"original-seg-mp4")
        Path(overlap_path).write_bytes(b"original-overlap-mp4")

        entry = {"stem": "seg_0001", "frames": 10, "context_frames": 4}
        images = _FakeTensor(10)

        # Failure while writing segment MP4
        def fail_segment(path, *a, **kw):
            Path(path).write_bytes(b"partial-seg")
            raise RuntimeError("encoder crash")

        with mock.patch.object(media, "exit_motion_score", return_value=0.0), \
                mock.patch.object(media, "write_segment_video", side_effect=fail_segment):
            with self.assertRaises(RuntimeError):
                nodes._write_video(self.root, entry, images, 24, 18, None, 24000, [])

        self.assertEqual(Path(seg_path).read_bytes(), b"original-seg-mp4")
        self.assertEqual(Path(overlap_path).read_bytes(), b"original-overlap-mp4")
        self._assert_no_temps(self.root)

        # Segment succeeds, overlap MP4 fails -> video_path rolled back (#267), overlap intact, no temp left behind
        call_paths = []
        cancel_callbacks = []
        cancel_sentinel = lambda: None

        def fail_overlap(path, *a, **kw):
            call_paths.append(path)
            cancel_callbacks.append(kw.get("check_cancel"))
            if len(call_paths) == 1:
                Path(path).write_bytes(b"new-seg-mp4")
                return (64, 64)
            Path(path).write_bytes(b"partial-overlap")
            raise RuntimeError("overlap encoder crash")

        with mock.patch.object(media, "exit_motion_score", return_value=0.0), \
                mock.patch.object(media, "write_segment_video", side_effect=fail_overlap):
            with self.assertRaises(RuntimeError):
                nodes._write_video(self.root, entry, images, 24, 18, None, 24000, [], check_cancel=cancel_sentinel)

        self.assertNotEqual(call_paths[0], seg_path)
        self.assertNotEqual(call_paths[1], overlap_path)
        self.assertNotEqual(call_paths[1], overlap_path + ".tmp.mp4")
        self.assertEqual(cancel_callbacks, [cancel_sentinel, cancel_sentinel])
        self.assertFalse(os.path.exists(seg_path))
        self.assertEqual(Path(overlap_path).read_bytes(), b"original-overlap-mp4")
        self._assert_no_temps(self.root)

    def test_partial_video_keep_source_audio_failure_preserves_existing_and_cleans_temps(self):
        video_dst = os.path.join(self.root, "seq_source.mp4")
        audio_dst = os.path.join(self.root, "seq_source.safetensors")
        Path(video_dst).write_bytes(b"old-source-mp4")
        Path(audio_dst).write_bytes(b"old-source-audio")
        store.write_manifest(self.root, store.empty_manifest("seq"))

        images = {"video1": _FakeTensor(10)}
        audios = {"video_audio1": {"waveform": _FakeTensor(1), "sample_rate": 24000}}
        written_video_paths = []

        def fake_write_video(path, *a, **kw):
            written_video_paths.append(path)
            Path(path).write_bytes(b"staged-new-video")
            return (64, 64)

        def fail_save_audio(tensors, path, metadata=None):
            Path(path).write_bytes(b"partial-audio")
            raise RuntimeError("audio write failed")

        with mock.patch.object(media, "write_segment_video", side_effect=fake_write_video), \
                mock.patch.object(partial_video, "save_file", side_effect=fail_save_audio):
            with self.assertRaises(RuntimeError):
                partial_video.keep_source(self.root, "seq", "video1", images, audios, 64, 64, lambda s: f"h:{s}")

        self.assertEqual(len(written_video_paths), 1)
        self.assertNotEqual(written_video_paths[0], os.path.join(self.root, "seq_source.mp4.tmp.mp4"))
        # Neither video nor audio destination was overwritten because audio staging failed before lock/replace
        self.assertEqual(Path(video_dst).read_bytes(), b"old-source-mp4")
        self.assertEqual(Path(audio_dst).read_bytes(), b"old-source-audio")
        self._assert_no_temps(self.root)

    def test_frame_png_and_scene_map_preview_png_failures_preserve_existing_and_clean_temps(self):
        frame_path = os.path.join(self.root, "seg_0001_first.png")
        Path(frame_path).write_bytes(b"existing-frame-png")

        fake_img = Image.new("RGB", (4, 4), (100, 120, 140))

        def fail_save(target, *a, **kw):
            Path(target).write_bytes(b"corrupt-png")
            raise RuntimeError("png encode failed")

        with mock.patch.object(store.Image, "fromarray", return_value=fake_img), \
                mock.patch.object(fake_img, "save", side_effect=fail_save):
            with self.assertRaises(RuntimeError):
                store._save_frame(frame_path, _FakeTensor(1))

        self.assertEqual(Path(frame_path).read_bytes(), b"existing-frame-png")
        self._assert_no_temps(self.root)

        # Scene map preview PNG failure leaves no partial preview or leftover temp
        preview_dir = os.path.join(self.root, "previews")
        os.makedirs(preview_dir, exist_ok=True)
        bg = Image.new("RGB", (16, 16), (20, 40, 60))

        def fail_preview_save(self_img, target, *a, **kw):
            Path(target).write_bytes(b"corrupt-preview")
            raise RuntimeError("preview save failed")

        with mock.patch.object(scene_map.folder_paths, "get_temp_directory", return_value=preview_dir), \
                mock.patch.object(Image.Image, "save", fail_preview_save):
            with self.assertRaises(RuntimeError):
                scene_map._preview(bg)

        self.assertEqual(os.listdir(preview_dir), [])

    def test_json_sidecar_helpers_preserve_existing_and_clean_temps_on_failure(self):
        # 1. store._write_held
        held_path = os.path.join(self.root, store.HELD)
        Path(held_path).write_text('{"version": 1, "files": ["a"], "takes": []}', encoding="utf-8")
        with mock.patch.object(json, "dump", side_effect=RuntimeError("held fail")):
            with self.assertRaises(RuntimeError):
                store._write_held(self.root, {"files": ["b"], "takes": []})
        self.assertEqual(json.loads(Path(held_path).read_text(encoding="utf-8"))["files"], ["a"])
        self._assert_no_temps(self.root)

        # 2. box_checks.save
        checks_path = os.path.join(self.root, box_checks.FILE)
        Path(checks_path).write_text('{"version": 1, "boxes": {"a": {"ok": true}}}', encoding="utf-8")
        with mock.patch.object(json, "dump", side_effect=RuntimeError("checks fail")):
            with self.assertRaises(RuntimeError):
                box_checks.save(self.root, "b", {"ok": False})
        self.assertEqual(box_checks.load(self.root), {"a": {"ok": True}})
        self._assert_no_temps(self.root)

        # 3. story_keys.save
        keys_path = os.path.join(self.root, "keys.json")
        Path(keys_path).write_text('{"example.com": "old"}', encoding="utf-8")
        with mock.patch.object(story_keys, "_path", return_value=keys_path), \
                mock.patch.object(json, "dump", side_effect=RuntimeError("keys fail")):
            with self.assertRaises(RuntimeError):
                story_keys.save("https://example.com", "new")
        self.assertEqual(json.loads(Path(keys_path).read_text(encoding="utf-8")), {"example.com": "old"})
        self._assert_no_temps(self.root)

        # 4. takes.mark
        marks_path = os.path.join(self.root, takes.MARKS)
        Path(marks_path).write_text('{"version": 1, "takes": {"t1": {"rating": 5, "tag": "good"}}}', encoding="utf-8")
        with mock.patch.object(json, "dump", side_effect=RuntimeError("marks fail")):
            with self.assertRaises(RuntimeError):
                takes.mark(self.root, "t2", 3, "ok")
        self.assertEqual(takes.marks(self.root), {"t1": {"rating": 5, "tag": "good"}})
        self._assert_no_temps(self.root)

        # 5. disk_cache.save
        cache_dir = os.path.join(self.root, "cache")
        os.makedirs(cache_dir, exist_ok=True)
        cache_path = os.path.join(cache_dir, "k.safetensors")
        sidecar_path = os.path.join(cache_dir, "k.json")
        Path(cache_path).write_bytes(b"old-cache-bytes")
        Path(sidecar_path).write_text('{"old": true}', encoding="utf-8")

        def fail_cache_save(tensors, path, metadata=None):
            Path(path).write_bytes(b"partial-cache")
            raise RuntimeError("cache save fail")

        with mock.patch.object(disk_cache, "entry_paths", return_value=(cache_path, sidecar_path)), \
                mock.patch.object(disk_cache, "save_file", side_effect=fail_cache_save):
            with self.assertRaises(RuntimeError):
                disk_cache.save("ns", "k", {"v": 1}, {"new": True})
        self.assertEqual(Path(cache_path).read_bytes(), b"old-cache-bytes")
        self.assertEqual(json.loads(Path(sidecar_path).read_text(encoding="utf-8")), {"old": True})
        self._assert_no_temps(cache_dir)

    def test_replace_with_retry_handles_windows_sharing_violation_and_fails_fast_on_other_oserror(self):
        src = os.path.join(self.root, "src.tmp")
        dst = os.path.join(self.root, "dst.json")
        Path(src).write_text('{"ok": true}', encoding="utf-8")

        real_replace = os.replace
        calls = {"count": 0}

        def sharing_violation_then_ok(s, d):
            calls["count"] += 1
            if calls["count"] == 1:
                err = OSError("sharing violation")
                err.winerror = 32
                raise err
            if calls["count"] == 2:
                err = OSError("access denied")
                err.winerror = 5
                raise err
            return real_replace(s, d)

        with mock.patch.object(os, "replace", side_effect=sharing_violation_then_ok), \
                mock.patch.object(time, "sleep") as sleep_mock:
            atomic_io.replace_with_retry(src, dst)

        self.assertEqual(calls["count"], 3)
        self.assertEqual(sleep_mock.call_count, 2)
        self.assertEqual(Path(dst).read_text(encoding="utf-8"), '{"ok": true}')

        # Non-retryable OSError (e.g. ENOENT / no retryable winerror) fails immediately without sleeping
        non_retry_calls = {"count": 0}

        def non_retryable(s, d):
            non_retry_calls["count"] += 1
            raise FileNotFoundError("missing source")

        with mock.patch.object(os, "replace", side_effect=non_retryable), \
                mock.patch.object(time, "sleep") as sleep_mock:
            with self.assertRaises(FileNotFoundError):
                atomic_io.replace_with_retry(src, dst)
        self.assertEqual(non_retry_calls["count"], 1)
        self.assertEqual(sleep_mock.call_count, 0)

    def test_disk_cache_tracks_active_tmp_paths_through_atomic_io(self):
        cache_root = os.path.join(self.root, "cache_root")
        key = "ab" + "0" * 62
        seen_active = []

        def spy_save_file(tensors, path, metadata=None):
            with disk_cache._ACTIVE_TMP_LOCK:
                seen_active.append(disk_cache._norm_path(path) in disk_cache._ACTIVE_TMP_PATHS)
            Path(path).write_bytes(b"safetensors-data")

        real_dump = json.dump

        def spy_dump(data, fp, **kwargs):
            with disk_cache._ACTIVE_TMP_LOCK:
                seen_active.append(len(disk_cache._ACTIVE_TMP_PATHS) > 0)
            return real_dump(data, fp, **kwargs)

        with mock.patch.object(disk_cache, "cache_root", return_value=cache_root), \
                mock.patch.object(disk_cache, "save_file", side_effect=spy_save_file), \
                mock.patch.object(atomic_io.json, "dump", side_effect=spy_dump):
            disk_cache.save("ns", key, {"v": 1}, {"version": disk_cache.VERSION, "key": key})

        self.assertEqual(seen_active, [True, True])
        with disk_cache._ACTIVE_TMP_LOCK:
            self.assertEqual(len(disk_cache._ACTIVE_TMP_PATHS), 0)
        path, sidecar = os.path.join(cache_root, "ns", "ab", key + ".safetensors"), os.path.join(cache_root, "ns", "ab", key + ".json")
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.path.isfile(sidecar))


class SequenceRWLockUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-rwlock-upgrade-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.seq = os.path.join(self.root, "seq")

    def test_concurrent_readers_attempting_upgrade_raise_runtime_error_without_deadlock(self):
        barrier = threading.Barrier(2, timeout=5)
        results = []
        results_lock = threading.Lock()

        def reader_try_upgrade():
            with nodes.sequence_read_lock(self.seq):
                barrier.wait()
                try:
                    with nodes.sequence_lock(self.seq):
                        outcome = "acquired"
                except RuntimeError as exc:
                    outcome = f"RuntimeError:{exc}"
                with results_lock:
                    results.append(outcome)

        t1 = threading.Thread(target=reader_try_upgrade)
        t2 = threading.Thread(target=reader_try_upgrade)
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertFalse(t1.is_alive(), "Thread 1 deadlocked on read-to-write lock upgrade")
        self.assertFalse(t2.is_alive(), "Thread 2 deadlocked on read-to-write lock upgrade")
        self.assertEqual(len(results), 2)
        for item in results:
            self.assertTrue(item.startswith("RuntimeError:"), f"Expected RuntimeError, got {item}")

        # Lock remains healthy and acquirable for writing afterwards
        with nodes.sequence_lock(self.seq):
            with nodes.sequence_read_lock(self.seq):
                with nodes.sequence_lock(self.seq):
                    pass


class JoinChainLockTest(unittest.TestCase):
    def test_join_chain_execute_acquires_sequence_read_lock_before_reads(self):
        events = []

        class _TrackingReadLock:
            def __init__(self, folder):
                self.folder = folder

            def __enter__(self):
                events.append(("enter", self.folder))
                return self

            def __exit__(self, exc_type, exc, tb):
                events.append(("exit", self.folder))
                return False

        def fake_load_manifest(folder):
            events.append(("load_manifest", folder))
            return {"segments": []}

        def fake_chain_latent(folder, manifest, first, last, **_kwargs):
            events.append(("chain_latent", folder))
            return {"samples": "ok"}, "joined"

        with tempfile.TemporaryDirectory(prefix="h3c-join-") as root:
            expected_folder = os.path.join(root, "demo")
            with mock.patch.object(nodes, "sequences_root", return_value=root), \
                    mock.patch.object(nodes, "sequence_read_lock", side_effect=_TrackingReadLock), \
                    mock.patch.object(store, "load_manifest", side_effect=fake_load_manifest), \
                    mock.patch.object(windows, "chain_latent", side_effect=fake_chain_latent):
                windows.H3C_JoinChain.execute("demo", 1, 0)

        self.assertEqual(
            events,
            [
                ("enter", expected_folder),
                ("load_manifest", expected_folder),
                ("chain_latent", expected_folder),
                ("exit", expected_folder),
            ],
        )


class ExtensionInvalidationAndConfigIsolationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="h3c-ext-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.ext_id = "hot-reload-ext"
        self.addCleanup(ext_loader.invalidate_extension, self.ext_id)

    def _make_extension_dir(self, parent: Path, version_tag: str) -> Path:
        ext_dir = parent / f"src-{version_tag}"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "extension.json").write_text(
            json.dumps({
                "schema_version": 1,
                "id": self.ext_id,
                "name": "Hot Reload Ext",
                "version": f"1.0.{version_tag}",
                "description": "Hot reload test extension",
                "entry": "main.py",
                "hooks": ["after_render"],
                "tools": [],
            }),
            encoding="utf-8",
        )
        (ext_dir / "main.py").write_text(
            f"VERSION_TAG = {version_tag!r}\n"
            "def after_render(payload, ctx):\n"
            "    return {'version': VERSION_TAG}\n"
            "def echo(payload, ctx):\n"
            "    return {'version': VERSION_TAG}\n"
            "HOOKS = {'after_render': after_render}\n"
            "TOOLS = {'echo': echo}\n",
            encoding="utf-8",
        )
        return ext_dir

    def test_reinstall_and_uninstall_evict_loader_cache_and_sys_modules(self):
        dest_root = self.root / "installed"
        dest_root.mkdir()
        src_v1 = self._make_extension_dir(self.root, "1")
        src_v2 = self._make_extension_dir(self.root, "2")

        rec1 = ext_installer.install_extension(src_v1, dest_root=dest_root)
        loaded1 = ext_loader.load_extension(rec1)
        self.assertEqual(loaded1.module.VERSION_TAG, "1")
        pkg_name = f"h3c_ext.{ext_loader.sanitize_package_id(self.ext_id)}"
        self.assertIn(pkg_name, sys.modules)
        self.assertIn((self.ext_id, str(rec1.entry)), ext_loader._CACHE)

        # Reinstall v2 with overwrite=True -> cache & sys.modules evicted immediately
        rec2 = ext_installer.install_extension(src_v2, dest_root=dest_root, overwrite=True)
        self.assertNotIn((self.ext_id, str(rec1.entry)), ext_loader._CACHE)
        self.assertNotIn(pkg_name, sys.modules)

        loaded2 = ext_loader.load_extension(rec2)
        self.assertEqual(loaded2.module.VERSION_TAG, "2")

        # Uninstall -> cache & sys.modules evicted immediately
        removed = ext_installer.uninstall_extension(self.ext_id, dest_root=dest_root)
        self.assertTrue(removed)
        self.assertNotIn((self.ext_id, str(rec2.entry)), ext_loader._CACHE)
        self.assertNotIn(pkg_name, sys.modules)

    async def test_concurrent_async_hooks_and_tools_isolate_ctx_config(self):
        ready = asyncio.Event()
        seen = []

        async def async_hook(payload, ctx):
            initial = dict(ctx.config)
            seen.append(("hook_start", payload["tag"], initial, ctx.extra, ctx.logger))
            if len([x for x in seen if x[0] == "hook_start"]) == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), timeout=2.0)
            after = dict(ctx.config)
            return {"initial": initial, "after": after, "extra_id": id(ctx.extra), "logger_id": id(ctx.logger)}

        tool_ready = asyncio.Event()
        tool_starts = 0

        async def async_tool(payload, ctx):
            nonlocal tool_starts
            initial = dict(ctx.config)
            tool_starts += 1
            if tool_starts == 2:
                tool_ready.set()
            await asyncio.wait_for(tool_ready.wait(), timeout=2.0)
            after = dict(ctx.config)
            return {"initial": initial, "after": after, "extra_id": id(ctx.extra), "logger_id": id(ctx.logger)}

        rec = ext_registry.ExtensionRecord(
            id="iso-ext",
            name="Iso Ext",
            version="1.0.0",
            description="Isolation test",
            root=self.root,
            entry=self.root / "main.py",
            hooks=("after_render",),
            tools=("t",),
            ui=(),
            requirements=(),
            default_config={},
            missing_requirements=(),
            manifest={},
        )
        loaded = ext_loader.LoadedExtension(
            record=rec,
            package_name="h3c_ext.iso_ext",
            module=types.ModuleType("h3c_ext.iso_ext.main"),
            hooks={"after_render": async_hook},
            tools={"t": async_tool},
        )
        shared_logger = logging.getLogger("test.iso")
        shared_extra = {"marker": "shared"}
        original_config = {"base": True}
        ctx = ext_context.ExtensionContext(
            project_id="p1",
            project_dir=self.root,
            output_dir=self.root,
            timeline={},
            config=original_config,
            generate_text=None,
            queue_render=None,
            logger=shared_logger,
            extra=shared_extra,
        )

        res_a, res_b = await asyncio.gather(
            ext_pipeline.run_hook_async("after_render", {"tag": "A"}, [(loaded, {"slot": "A"})], ctx),
            ext_pipeline.run_hook_async("after_render", {"tag": "B"}, [(loaded, {"slot": "B"})], ctx),
        )
        self.assertEqual(res_a["initial"], {"slot": "A"})
        self.assertEqual(res_a["after"], {"slot": "A"})
        self.assertEqual(res_b["initial"], {"slot": "B"})
        self.assertEqual(res_b["after"], {"slot": "B"})
        self.assertEqual(res_a["extra_id"], id(shared_extra))
        self.assertEqual(res_a["logger_id"], id(shared_logger))
        self.assertEqual(ctx.config, {"base": True})

        tool_a, tool_b = await asyncio.gather(
            ext_pipeline.call_tool_async(loaded, "t", {"tag": "A"}, ctx, config={"tool_cfg": "A"}),
            ext_pipeline.call_tool_async(loaded, "t", {"tag": "B"}, ctx, config={"tool_cfg": "B"}),
        )
        self.assertEqual(tool_a["initial"], {"tool_cfg": "A"})
        self.assertEqual(tool_a["after"], {"tool_cfg": "A"})
        self.assertEqual(tool_b["initial"], {"tool_cfg": "B"})
        self.assertEqual(tool_b["after"], {"tool_cfg": "B"})
        self.assertEqual(tool_a["extra_id"], id(shared_extra))
        self.assertEqual(tool_a["logger_id"], id(shared_logger))
        self.assertEqual(ctx.config, {"base": True})


class RoutesExecutorLifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_aiohttp_app_cleanup_and_atexit_shutdown_executors(self):
        from aiohttp import web

        seq_exec = mock.MagicMock()
        fast_exec = mock.MagicMock()

        app = web.Application()
        fake_routes = web.RouteTableDef()
        instance = types.SimpleNamespace(routes=fake_routes, app=app)

        fake_runner = mock.MagicMock()
        fake_runner.start = mock.AsyncMock()
        fake_runner.close = mock.AsyncMock()

        import server

        proxy_exec = mock.MagicMock()

        with mock.patch.object(server.PromptServer, "instance", instance, create=True), \
                mock.patch.object(routes, "_SEQUENCE_EXECUTOR", seq_exec), \
                mock.patch.object(routes, "_FAST_EXECUTOR", fast_exec), \
                mock.patch.object(routes, "_PROXY_EXECUTOR", proxy_exec), \
                mock.patch.object(routes.studio_batches, "get_runner", return_value=fake_runner), \
                mock.patch.object(routes.story_vram, "register_prompt_hook"), \
                mock.patch("h3_continuity.timeline_api.routes.runtime", return_value=mock.MagicMock()), \
                mock.patch("h3_continuity.timeline_api.routes.register"), \
                mock.patch("h3_continuity.agent_api.routes.register"):
            self.assertTrue(routes.register())
            self.assertGreaterEqual(len(app.on_cleanup), 2)
            for cb in app.on_cleanup:
                await cb(app)

        seq_exec.shutdown.assert_called_once_with(wait=False)
        fast_exec.shutdown.assert_called_once_with(wait=False)
        proxy_exec.shutdown.assert_called_once_with(wait=False)
        fake_runner.close.assert_awaited_once()

        # Verify atexit fallback handler shuts down all executors
        seq_exec.reset_mock()
        fast_exec.reset_mock()
        proxy_exec.reset_mock()
        with mock.patch.object(routes, "_SEQUENCE_EXECUTOR", seq_exec), \
                mock.patch.object(routes, "_FAST_EXECUTOR", fast_exec), \
                mock.patch.object(routes, "_PROXY_EXECUTOR", proxy_exec):
            routes._shutdown_executors(wait=False)
        seq_exec.shutdown.assert_called_once_with(wait=False)
        fast_exec.shutdown.assert_called_once_with(wait=False)
        proxy_exec.shutdown.assert_called_once_with(wait=False)

        # Verify routes.py registers _shutdown_executors with atexit on import
        orig_seq = routes._SEQUENCE_EXECUTOR
        orig_fast = routes._FAST_EXECUTOR
        orig_proxy = routes._PROXY_EXECUTOR
        try:
            with mock.patch.object(atexit, "register") as mock_atexit:
                importlib.reload(routes)
            registered_fns = [call.args[0] for call in mock_atexit.call_args_list if call.args]
            self.assertIn(routes._shutdown_executors, registered_fns)
            self.assertEqual(routes._SEQUENCE_EXECUTOR._max_workers, 6)
            self.assertEqual(routes._FAST_EXECUTOR._max_workers, 8)
            self.assertEqual(routes._PROXY_EXECUTOR._max_workers, 2)
            routes._shutdown_executors(wait=False)
        finally:
            routes._SEQUENCE_EXECUTOR = orig_seq
            routes._FAST_EXECUTOR = orig_fast
            routes._PROXY_EXECUTOR = orig_proxy


if __name__ == "__main__":
    unittest.main()
