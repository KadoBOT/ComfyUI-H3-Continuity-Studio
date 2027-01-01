"""Unit and concurrency tests for staged video builds promoted under sequence_lock."""

import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

import av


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
        np_stub.float64 = "float64"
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
            def _add(self, method, path):
                return lambda fn: fn

            get = post = delete = patch = put = _add

        web_stub.RouteTableDef = _RouteTableDef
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


from h3_continuity import media, nodes, partial_video, store  # noqa: E402


def _write_tiny_mp4(path, color_rgb=(32, 64, 96), num_frames=4, width=32, height=32, fps=24):
    """Write a small valid H.264 MP4 file using PyAV."""
    import numpy as np

    arr = np.full((height, width, 3), color_rgb, dtype=np.uint8)
    with av.open(path, mode="w") as container:
        stream = container.add_stream("libx264", rate=Fraction(fps))
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        for idx in range(num_frames):
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame = frame.reformat(format="yuv420p")
            frame.pts = idx
            frame.time_base = Fraction(1, fps)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)


class MediaStageOnlyTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-stage-media-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.clip = os.path.join(self.root, "seg_0001.mp4")
        _write_tiny_mp4(self.clip)

    def test_build_full_video_stage_only_keeps_live_destination_untouched(self):
        dst = os.path.join(self.root, "seq_full.mp4")
        tmp = os.path.join(self.root, "seq_full.worker.tmp.mp4")
        Path(dst).write_bytes(b"live-destination-bytes")

        written, note = media.build_full_video(dst, [self.clip], None, 18, temporary=tmp, stage_only=True)

        self.assertEqual(written, tmp)
        self.assertTrue(os.path.isfile(tmp))
        self.assertGreater(os.path.getsize(tmp), 0)
        # Live destination must not have been overwritten.
        self.assertEqual(Path(dst).read_bytes(), b"live-destination-bytes")

    def test_build_full_video_default_replaces_destination(self):
        dst = os.path.join(self.root, "seq_full.mp4")
        tmp = os.path.join(self.root, "seq_full.sync.tmp.mp4")
        Path(dst).write_bytes(b"old-destination-bytes")

        written, _ = media.build_full_video(dst, [self.clip], None, 18, temporary=tmp)

        self.assertEqual(written, dst)
        self.assertFalse(os.path.exists(tmp))
        self.assertNotEqual(Path(dst).read_bytes(), b"old-destination-bytes")

    def test_build_full_video_stage_only_cleans_temp_on_cancel(self):
        dst = os.path.join(self.root, "seq_full.mp4")
        tmp = os.path.join(self.root, "seq_full.cancel.tmp.mp4")
        Path(dst).write_bytes(b"live-destination-bytes")
        calls = {"n": 0}

        def cancel_at_end():
            calls["n"] += 1
            if calls["n"] >= 3:
                raise RuntimeError("cancelled")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            media.build_full_video(
                dst, [self.clip], None, 18, temporary=tmp, stage_only=True, check_cancel=cancel_at_end
            )

        self.assertFalse(os.path.exists(tmp))
        self.assertEqual(Path(dst).read_bytes(), b"live-destination-bytes")

    def test_staged_replace_keeps_existing_file_untouched_and_cleans_unique_file_on_commit_failure(self):
        dst = os.path.join(self.root, "seq_full.mp4")
        tmp = os.path.join(self.root, "seq_full.tmp.mp4")
        Path(dst).write_bytes(b"committed-v1")
        Path(tmp).write_bytes(b"staged-v2")
        written_paths = []

        with self.assertRaisesRegex(OSError, "manifest write failed"):
            with media.staged_replace(tmp, dst) as (written, note):
                written_paths.append(written)
                self.assertNotEqual(written, dst)
                self.assertEqual(note, "")
                # Existing committed file must remain untouched even before manifest commit.
                self.assertEqual(Path(dst).read_bytes(), b"committed-v1")
                self.assertEqual(Path(written).read_bytes(), b"staged-v2")
                raise OSError("manifest write failed")

        self.assertEqual(Path(dst).read_bytes(), b"committed-v1")
        self.assertEqual(len(written_paths), 1)
        self.assertFalse(os.path.exists(written_paths[0]))
        self.assertFalse(os.path.exists(tmp))
        leftovers = [f for f in os.listdir(self.root) if ".tmp" in f]
        self.assertEqual(leftovers, [])

    def test_staged_replace_removes_new_file_when_no_prior_file_and_commit_fails(self):
        dst = os.path.join(self.root, "seq_brand_new.mp4")
        tmp = os.path.join(self.root, "seq_brand_new.tmp.mp4")
        Path(tmp).write_bytes(b"staged-new")

        with self.assertRaisesRegex(OSError, "disk full"):
            with media.staged_replace(tmp, dst) as (written, _):
                self.assertEqual(written, dst)
                self.assertTrue(os.path.isfile(dst))
                raise OSError("disk full")

        self.assertFalse(os.path.exists(dst))
        self.assertFalse(os.path.exists(tmp))
        leftovers = [f for f in os.listdir(self.root) if ".tmp" in f]
        self.assertEqual(leftovers, [])

    def test_staged_replace_falls_back_to_unique_filename_on_permission_error_and_cleans_on_failure(self):
        dst = os.path.join(self.root, "seq_locked.mp4")
        tmp = os.path.join(self.root, "seq_locked.tmp.mp4")
        Path(tmp).write_bytes(b"staged-v2")
        real_replace = os.replace

        def fail_on_dst(src, target):
            if target == dst:
                raise PermissionError("file in use")
            return real_replace(src, target)

        written_paths = []
        with mock.patch.object(os, "replace", side_effect=fail_on_dst):
            with self.assertRaisesRegex(OSError, "manifest write failed"):
                with media.staged_replace(tmp, dst) as (written, note):
                    written_paths.append(written)
                    self.assertNotEqual(written, dst)
                    self.assertIn("open in another program", note)
                    self.assertEqual(Path(written).read_bytes(), b"staged-v2")
                    raise OSError("manifest write failed")

        self.assertEqual(len(written_paths), 1)
        self.assertFalse(os.path.exists(written_paths[0]))
        self.assertFalse(os.path.exists(dst))
        leftovers = [f for f in os.listdir(self.root) if ".tmp" in f]
        self.assertEqual(leftovers, [])

    def test_same_second_consecutive_exports_and_locked_fallback_use_distinct_unique_filenames(self):
        import datetime as _dt

        fixed_now = _dt.datetime(2026, 12, 31, 12, 0, 0)

        class _FrozenDatetime(_dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now

        subdir = tempfile.mkdtemp(dir=self.root)
        dst = os.path.join(subdir, "seq_full.mp4")
        Path(dst).write_bytes(b"committed-v1")

        # Two consecutive staged_replace promotions in the exact same second must get distinct names
        # and leave dst untouched throughout.
        tmp1 = os.path.join(subdir, "seq_full.w1.tmp.mp4")
        tmp2 = os.path.join(subdir, "seq_full.w2.tmp.mp4")
        Path(tmp1).write_bytes(b"export-v2")
        Path(tmp2).write_bytes(b"export-v3")

        with mock.patch.object(media.datetime, "datetime", _FrozenDatetime):
            with media.staged_replace(tmp1, dst) as (written1, _):
                self.assertNotEqual(written1, dst)
                self.assertEqual(Path(dst).read_bytes(), b"committed-v1")
            with media.staged_replace(tmp2, dst) as (written2, _):
                self.assertNotEqual(written2, dst)
                self.assertNotEqual(written2, written1)
                self.assertEqual(Path(dst).read_bytes(), b"committed-v1")
                self.assertEqual(Path(written1).read_bytes(), b"export-v2")
                self.assertEqual(Path(written2).read_bytes(), b"export-v3")

            # Locked-file fallback in media._replace must also produce distinct names within the same second.
            real_replace = os.replace

            def lock_dst(src, target):
                if target == dst:
                    raise PermissionError("locked")
                return real_replace(src, target)

            tmp3 = os.path.join(subdir, "seq_full.w3.tmp.mp4")
            tmp4 = os.path.join(subdir, "seq_full.w4.tmp.mp4")
            Path(tmp3).write_bytes(b"fallback-v4")
            Path(tmp4).write_bytes(b"fallback-v5")
            with mock.patch.object(os, "replace", side_effect=lock_dst):
                alt1, _ = media._replace(tmp3, dst)
                alt2, _ = media._replace(tmp4, dst)
            self.assertNotEqual(alt1, alt2)
            self.assertEqual(Path(alt1).read_bytes(), b"fallback-v4")
            self.assertEqual(Path(alt2).read_bytes(), b"fallback-v5")
            self.assertEqual(Path(dst).read_bytes(), b"committed-v1")


class FullVideoStagedConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-stage-full-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.name = "scene"
        self.clip_a = os.path.join(self.root, "seg_0001_a.mp4")
        self.clip_b = os.path.join(self.root, "seg_0001_b.mp4")
        _write_tiny_mp4(self.clip_a, color_rgb=(200, 40, 40))
        _write_tiny_mp4(self.clip_b, color_rgb=(40, 40, 200))

    def tearDown(self):
        nodes.wait_full_video(self.root, timeout=5)
        with nodes._BUILDS_LOCK:
            for k in [k for k in nodes._BUILDS if k[0] == os.path.normcase(self.root)]:
                nodes._BUILDS.pop(k, None)

    def _seg(self, filename, stem):
        return {
            "index": 1,
            "stem": stem,
            "frames": 4,
            "video": {"file": filename, "fps": 24, "color_space": "sRGB"},
        }

    def _make_plan(self, seg, fp, *, kind="full", delivery_spec=None):
        manifest = {"name": self.name, "segments": [seg]}
        plan = {
            "folder": self.root,
            "name": self.name,
            "manifest": manifest,
            "segments": [dict(seg)],
            "windows": [(os.path.join(self.root, seg["video"]["file"]), 0, None)],
            "audio": None,
            "crf": 18,
            "bridges": [],
            "sources": (),
            "fingerprint": fp,
            "build_fingerprint": fp,
            "heard": "",
            "kind": kind,
            "blend_seams": kind == "full",
            "preset": "veryfast",
            "loop_trim": False,
        }
        if delivery_spec is not None:
            plan["delivery"] = delivery_spec
        return plan

    def _assert_no_temps(self):
        leftovers = [f for f in os.listdir(self.root) if ".tmp" in f]
        self.assertEqual(leftovers, [], f"Leftover temp files: {leftovers}")

    def test_stale_full_video_worker_preserves_live_file_and_cleans_temp_and_unreferenced_stems(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        seg_b = self._seg("seg_0001_b.mp4", "seg_0001_b")
        live_full = os.path.join(self.root, f"{self.name}_full.mp4")
        Path(live_full).write_bytes(b"live-take-B-mp4-bytes")

        kept_stem = f"{self.name}_kept_stem.wav"
        stale_stem = f"{self.name}_stale_stem.wav"
        Path(os.path.join(self.root, kept_stem)).write_bytes(b"kept")
        Path(os.path.join(self.root, stale_stem)).write_bytes(b"stale")

        manifest_a = {"name": self.name, "segments": [seg_a]}
        store.write_manifest(self.root, manifest_a)

        fp_a = store.full_video_fingerprint(self.root, manifest_a, [], (), blend_seams=True)
        manifest_b = {
            "name": self.name,
            "segments": [seg_b],
            "full_video": {
                "file": f"{self.name}_full.mp4",
                "sources": "fp-take-b",
                "stems": [{"file": kept_stem}],
            },
        }
        fp_b = store.full_video_fingerprint(self.root, manifest_b, [], (), blend_seams=True)
        manifest_b["full_video"]["sources"] = fp_b

        started_encode = threading.Event()
        release_encode = threading.Event()
        real_build = media.build_full_video
        seen_stage_only = []

        def paused_build(*args, **kwargs):
            seen_stage_only.append(kwargs.get("stage_only"))
            result = real_build(*args, **kwargs)
            started_encode.set()
            self.assertTrue(release_encode.wait(timeout=5))
            return result

        plan_a = self._make_plan(
            seg_a,
            fp_a,
            delivery_spec={
                **media.resolve_delivery_spec(None, default_crf=18, check_available=False),
                "export_stems": True,
            },
        )

        with mock.patch.object(media, "build_full_video", side_effect=paused_build), \
                mock.patch.object(media, "export_audio_stems", return_value=[{"file": stale_stem}, {"file": kept_stem}]):
            status = nodes._start_full_video(plan_a)
            self.assertEqual(status, nodes.BUILDING)
            self.assertTrue(started_encode.wait(timeout=5))

            # Switch active take to B while worker A is finishing outside sequence_lock.
            with nodes.sequence_lock(self.root):
                store.write_manifest(self.root, manifest_b)
                Path(live_full).write_bytes(b"live-take-B-mp4-bytes")

            release_encode.set()
            nodes.wait_full_video(self.root, timeout=5)

        self.assertEqual(seen_stage_only, [True])
        # Live take-B MP4 and manifest entry must be completely intact.
        self.assertTrue(os.path.isfile(live_full))
        self.assertEqual(Path(live_full).read_bytes(), b"live-take-B-mp4-bytes")
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["full_video"]["file"], f"{self.name}_full.mp4")
        self.assertEqual(latest["full_video"]["sources"], fp_b)
        # Worker temp file and unreferenced stem must be removed; kept stem preserved.
        self._assert_no_temps()
        self.assertFalse(os.path.exists(os.path.join(self.root, stale_stem)))
        self.assertTrue(os.path.isfile(os.path.join(self.root, kept_stem)))

    def test_reverting_to_discarded_fingerprint_triggers_clean_rebuild(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        seg_b = self._seg("seg_0001_b.mp4", "seg_0001_b")
        manifest_a = {"name": self.name, "segments": [seg_a]}
        manifest_b = {"name": self.name, "segments": [seg_b]}
        store.write_manifest(self.root, manifest_a)

        fp_a = store.full_video_fingerprint(self.root, manifest_a, [], (), blend_seams=True)

        started_encode = threading.Event()
        release_encode = threading.Event()
        real_build = media.build_full_video

        def paused_first_build(*args, **kwargs):
            result = real_build(*args, **kwargs)
            started_encode.set()
            self.assertTrue(release_encode.wait(timeout=5))
            return result

        # 1. Start build for take A, then switch to take B so worker A discards as stale.
        with mock.patch.object(media, "build_full_video", side_effect=paused_first_build):
            self.assertEqual(nodes._start_full_video(self._make_plan(seg_a, fp_a)), nodes.BUILDING)
            self.assertTrue(started_encode.wait(timeout=5))
            with nodes.sequence_lock(self.root):
                store.write_manifest(self.root, manifest_b)
            release_encode.set()
            nodes.wait_full_video(self.root, timeout=5)

        state = nodes.full_video_state(self.root, "full")
        self.assertFalse(state["building"])
        self.assertIsNone(state["error"])
        self.assertIsNone(state["fingerprint"])

        # 2. Revert manifest back to take A and request build for the same fp_a again.
        with nodes.sequence_lock(self.root):
            store.write_manifest(self.root, manifest_a)

        status = nodes._start_full_video(self._make_plan(seg_a, fp_a))
        self.assertEqual(status, nodes.BUILDING)
        nodes.wait_full_video(self.root, timeout=5)

        live_full = os.path.join(self.root, f"{self.name}_full.mp4")
        self.assertTrue(os.path.isfile(live_full))
        self.assertGreater(os.path.getsize(live_full), 0)
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["full_video"]["file"], f"{self.name}_full.mp4")
        self.assertEqual(latest["full_video"]["sources"], fp_a)
        self._assert_no_temps()

    def test_real_encode_failure_still_caches_error_for_same_fingerprint(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        manifest_a = {"name": self.name, "segments": [seg_a]}
        store.write_manifest(self.root, manifest_a)
        fp_a = store.full_video_fingerprint(self.root, manifest_a, [], (), blend_seams=True)

        with mock.patch.object(media, "build_full_video", side_effect=RuntimeError("codec failed")):
            self.assertEqual(nodes._start_full_video(self._make_plan(seg_a, fp_a)), nodes.BUILDING)
            nodes.wait_full_video(self.root, timeout=5)

        state = nodes.full_video_state(self.root, "full")
        self.assertIn("codec failed", state["error"])
        # Same fingerprint returns cached error without spawning a new thread.
        again = nodes._start_full_video(self._make_plan(seg_a, fp_a))
        self.assertIn("codec failed", again)

    def test_superseded_draft_preserves_live_files_and_deletes_only_temp(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        live_full = os.path.join(self.root, f"{self.name}_full.mp4")
        live_draft = os.path.join(self.root, f"{self.name}_draft.mp4")
        Path(live_full).write_bytes(b"live-master-mp4")
        Path(live_draft).write_bytes(b"live-draft-mp4")

        manifest = {"name": self.name, "segments": [seg_a]}
        fp_master = store.full_video_fingerprint(self.root, manifest, [], (), blend_seams=True)
        fp_draft = store.full_video_fingerprint(self.root, manifest, [], (), blend_seams=False)
        manifest["full_video"] = {"file": f"{self.name}_full.mp4", "sources": fp_master}
        store.write_manifest(self.root, manifest)

        plan_draft = self._make_plan(seg_a, fp_draft, kind="draft")
        plan_draft["master_fingerprint"] = None  # force draft path (not promoted)

        note = nodes._finish_full_video(plan_draft)
        self.assertEqual(note, f"Full video: {live_full}.")
        self.assertEqual(Path(live_full).read_bytes(), b"live-master-mp4")
        self.assertEqual(Path(live_draft).read_bytes(), b"live-draft-mp4")
        self._assert_no_temps()

    def test_exception_after_staging_cleans_up_temp_and_preserves_live_file(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        live_full = os.path.join(self.root, f"{self.name}_full.mp4")
        Path(live_full).write_bytes(b"live-master-mp4")
        manifest = {"name": self.name, "segments": [seg_a]}
        store.write_manifest(self.root, manifest)
        fp_a = store.full_video_fingerprint(self.root, manifest, [], (), blend_seams=True)

        with mock.patch.object(store, "load_manifest", side_effect=OSError("manifest read error")):
            with self.assertRaisesRegex(OSError, "manifest read error"):
                nodes._finish_full_video(self._make_plan(seg_a, fp_a))

        self.assertEqual(Path(live_full).read_bytes(), b"live-master-mp4")
        self._assert_no_temps()

    def test_manifest_write_failure_restores_existing_recorded_full_mp4(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        live_full = os.path.join(self.root, f"{self.name}_full.mp4")
        Path(live_full).write_bytes(b"committed-full-mp4-v1")

        manifest = {
            "name": self.name,
            "segments": [seg_a],
            "full_video": {
                "file": f"{self.name}_full.mp4",
                "sources": "fp-old-committed",
            },
        }
        store.write_manifest(self.root, manifest)
        fp_a = store.full_video_fingerprint(self.root, manifest, [], (), blend_seams=True)
        plan_a = self._make_plan(seg_a, fp_a)
        plan_a["manifest"]["full_video"] = dict(manifest["full_video"])

        with mock.patch.object(store, "write_manifest", side_effect=OSError("manifest write failed")):
            with self.assertRaisesRegex(OSError, "manifest write failed"):
                nodes._finish_full_video(plan_a)

        # Previous committed MP4 bytes and manifest record must remain intact.
        self.assertTrue(os.path.isfile(live_full))
        self.assertEqual(Path(live_full).read_bytes(), b"committed-full-mp4-v1")
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["full_video"]["file"], f"{self.name}_full.mp4")
        self.assertEqual(latest["full_video"]["sources"], "fp-old-committed")
        self.assertEqual(plan_a["manifest"]["full_video"]["sources"], "fp-old-committed")
        self._assert_no_temps()

    def test_manifest_write_failure_keeps_committed_manifest_resolving_to_original_bytes_even_if_cleanup_blocked(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        live_full = os.path.join(self.root, f"{self.name}_full.mp4")
        Path(live_full).write_bytes(b"committed-full-mp4-v1")

        manifest = {
            "name": self.name,
            "segments": [seg_a],
            "full_video": {
                "file": f"{self.name}_full.mp4",
                "sources": "fp-old-committed",
            },
        }
        store.write_manifest(self.root, manifest)
        fp_a = store.full_video_fingerprint(self.root, manifest, [], (), blend_seams=True)
        plan_a = self._make_plan(seg_a, fp_a)
        plan_a["manifest"]["full_video"] = dict(manifest["full_video"])

        real_remove = os.remove

        def block_uncommitted_remove(path):
            if os.path.basename(path).startswith(f"{self.name}_full_"):
                raise PermissionError("player locked uncommitted export")
            return real_remove(path)

        with mock.patch.object(store, "write_manifest", side_effect=OSError("manifest write failed")), \
                mock.patch.object(media.os, "remove", side_effect=block_uncommitted_remove):
            with self.assertRaisesRegex(OSError, "manifest write failed"):
                nodes._finish_full_video(plan_a)

        # Committed manifest must still resolve directly to the original committed bytes
        # (not the uncommitted export), even when removing the uncommitted file failed.
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["full_video"]["file"], f"{self.name}_full.mp4")
        self.assertEqual(latest["full_video"]["sources"], "fp-old-committed")
        self.assertEqual(plan_a["manifest"]["full_video"]["sources"], "fp-old-committed")
        resolved_path = os.path.join(self.root, latest["full_video"]["file"])
        self.assertEqual(Path(resolved_path).read_bytes(), b"committed-full-mp4-v1")
        self._assert_no_temps()

        # A subsequent retry succeeds, commits a fresh unique filename, and prunes the superseded file.
        retry_plan = self._make_plan(seg_a, fp_a)
        retry_plan["manifest"]["full_video"] = dict(manifest["full_video"])
        note = nodes._finish_full_video(retry_plan)
        self.assertTrue(note.startswith("Full video:"), note)
        committed = store.load_manifest(self.root)
        self.assertEqual(committed["full_video"]["sources"], fp_a)
        committed_file = committed["full_video"]["file"]
        self.assertTrue(committed_file.startswith(f"{self.name}_full_") and committed_file.endswith(".mp4"))
        committed_path = os.path.join(self.root, committed_file)
        self.assertTrue(os.path.isfile(committed_path))
        self.assertNotEqual(Path(committed_path).read_bytes(), b"committed-full-mp4-v1")
        self.assertFalse(os.path.exists(live_full))
        self._assert_no_temps()

    def test_concurrent_two_build_interleaving_preserves_final_manifest_clip(self):
        seg_a = self._seg("seg_0001_a.mp4", "seg_0001_a")
        live_full = os.path.join(self.root, f"{self.name}_full.mp4")
        Path(live_full).write_bytes(b"committed-full-mp4-v0")

        manifest = {
            "name": self.name,
            "segments": [seg_a],
            "full_video": {
                "file": f"{self.name}_full.mp4",
                "sources": "fp-old-v0",
            },
        }
        store.write_manifest(self.root, manifest)
        fp_a = store.full_video_fingerprint(self.root, manifest, [], (), blend_seams=True)

        a_in_prune = threading.Event()
        release_a_prune = threading.Event()
        b_encoded = threading.Event()
        b_wrote_manifest = threading.Event()
        committed_files = []
        b_result = {}

        real_prune = nodes._prune_video_files
        real_write_manifest = store.write_manifest
        real_build_full_video = media.build_full_video
        lock_state = threading.Lock()
        first_prune_seen = {"done": False}
        b_tid = {"id": None}

        def tracked_build(*args, **kwargs):
            result = real_build_full_video(*args, **kwargs)
            if threading.get_ident() == b_tid["id"]:
                b_encoded.set()
            return result

        def tracked_write_manifest(folder, data, *args, **kwargs):
            res = real_write_manifest(folder, data, *args, **kwargs)
            file_name = (data.get("full_video") or {}).get("file")
            if file_name:
                with lock_state:
                    committed_files.append(file_name)
            if threading.get_ident() == b_tid["id"]:
                b_wrote_manifest.set()
            return res

        def paused_first_prune(*args, **kwargs):
            should_pause = False
            with lock_state:
                if not first_prune_seen["done"]:
                    first_prune_seen["done"] = True
                    should_pause = True
            if should_pause:
                a_in_prune.set()
                self.assertTrue(release_a_prune.wait(timeout=5))
            return real_prune(*args, **kwargs)

        def run_sync_b():
            b_tid["id"] = threading.get_ident()
            try:
                plan_b = self._make_plan(seg_a, fp_a)
                b_result["note"] = nodes._finish_full_video(plan_b)
            except BaseException as exc:
                b_result["error"] = exc

        with mock.patch.object(media, "build_full_video", side_effect=tracked_build), \
                mock.patch.object(store, "write_manifest", side_effect=tracked_write_manifest), \
                mock.patch.object(nodes, "_prune_video_files", side_effect=paused_first_prune):
            status = nodes._start_full_video(self._make_plan(seg_a, fp_a))
            self.assertEqual(status, nodes.BUILDING)
            self.assertTrue(a_in_prune.wait(timeout=5))

            # Build B runs on the synchronous path (bypassing _BUILDS) while Build A is between
            # manifest commit and pruning. Because publication and pruning are serialized under
            # sequence_lock, Build B must wait until Build A finishes pruning before committing.
            thread_b = threading.Thread(target=run_sync_b)
            thread_b.start()
            self.assertTrue(b_encoded.wait(timeout=5))
            self.assertFalse(b_wrote_manifest.wait(timeout=0.15))

            release_a_prune.set()
            nodes.wait_full_video(self.root, timeout=5)
            thread_b.join(timeout=5)
            self.assertFalse(thread_b.is_alive())

        self.assertNotIn("error", b_result)
        self.assertTrue(b_result["note"].startswith("Full video:"), b_result)
        self.assertEqual(len(committed_files), 2)
        self.assertNotEqual(committed_files[0], committed_files[1])

        latest = store.load_manifest(self.root)
        final_file = latest["full_video"]["file"]
        self.assertEqual(final_file, committed_files[1])
        final_path = os.path.join(self.root, final_file)
        self.assertTrue(os.path.isfile(final_path))
        self.assertGreater(os.path.getsize(final_path), 0)

        matching_full = [
            f for f in os.listdir(self.root)
            if f == f"{self.name}_full.mp4" or (f.startswith(f"{self.name}_full_") and f.endswith(".mp4"))
        ]
        self.assertEqual(matching_full, [final_file])
        self._assert_no_temps()


class PartialVideoStagedConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-stage-partial-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.name = "scene"
        self.source_file = f"{self.name}_source.mp4"
        self.seg_a_file = "seg_0001_a.mp4"
        self.seg_b_file = "seg_0001_b.mp4"
        _write_tiny_mp4(os.path.join(self.root, self.source_file), color_rgb=(80, 80, 80), num_frames=8)
        _write_tiny_mp4(os.path.join(self.root, self.seg_a_file), color_rgb=(200, 50, 50), num_frames=4)
        _write_tiny_mp4(os.path.join(self.root, self.seg_b_file), color_rgb=(50, 50, 200), num_frames=4)

        self.parsed = types.SimpleNamespace(
            boxes=[types.SimpleNamespace(id="b1"), types.SimpleNamespace(id="b2")],
            video_slices={"video_1"},
            trim_in=(),
            trim_out=(),
            clip_speeds=(),
            clip_reverses=(),
        )

    def tearDown(self):
        partial_video.wait(self.root, timeout=5)
        with partial_video._LOCK:
            partial_video._JOBS.pop(os.path.normcase(self.root), None)

    def _manifest(self, seg_file, stem):
        return {
            "name": self.name,
            "source": {
                "file": self.source_file,
                "audio": None,
                "slot": "video_1",
                "frames": 8,
                "width": 32,
                "height": 32,
                "fingerprint": "src-fp",
            },
            "segments": [
                {
                    "index": 1,
                    "stem": stem,
                    "frames": 4,
                    "video": {"file": seg_file, "fps": 24, "color_space": "sRGB"},
                }
            ],
        }

    def _assert_no_temps(self):
        leftovers = [f for f in os.listdir(self.root) if ".tmp" in f]
        self.assertEqual(leftovers, [], f"Leftover temp files: {leftovers}")

    def test_stale_partial_video_worker_preserves_live_partial_and_removes_temp(self):
        manifest_a = self._manifest(self.seg_a_file, "seg_0001_a")
        manifest_b = self._manifest(self.seg_b_file, "seg_0001_b")
        live_partial = os.path.join(self.root, f"{self.name}_partial.mp4")
        Path(live_partial).write_bytes(b"live-partial-take-B")
        manifest_b["partial_video"] = {
            "file": f"{self.name}_partial.mp4",
            "sources": "partial-fp-b",
            "rendered": 1,
            "boxes": 2,
        }
        store.write_manifest(self.root, manifest_a)

        started_encode = threading.Event()
        release_encode = threading.Event()
        real_build = media.build_full_video
        seen_stage_only = []

        def paused_build(*args, **kwargs):
            seen_stage_only.append(kwargs.get("stage_only"))
            result = real_build(*args, **kwargs)
            started_encode.set()
            self.assertTrue(release_encode.wait(timeout=5))
            return result

        with mock.patch.object(partial_video.rules, "visible_frames", return_value=4), \
                mock.patch.object(media, "build_full_video", side_effect=paused_build):
            rec, building, note = partial_video.start_build(
                self.root, self.name, self.parsed, manifest_a, {0}, (), 18
            )
            self.assertIsNone(rec)
            self.assertTrue(building)
            self.assertEqual(note, "")
            self.assertTrue(started_encode.wait(timeout=5))

            # Manifest changes to take B with its own live partial video before worker A acquires lock.
            with nodes.sequence_lock(self.root):
                store.write_manifest(self.root, manifest_b)
                Path(live_partial).write_bytes(b"live-partial-take-B")

            release_encode.set()
            partial_video.wait(self.root, timeout=5)

        self.assertEqual(seen_stage_only, [True])
        self.assertTrue(os.path.isfile(live_partial))
        self.assertEqual(Path(live_partial).read_bytes(), b"live-partial-take-B")
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["partial_video"]["file"], f"{self.name}_partial.mp4")
        self.assertEqual(latest["partial_video"]["sources"], "partial-fp-b")
        self._assert_no_temps()
        self.assertEqual(partial_video.state(self.root), {"building": False, "fingerprint": None, "error": None})

    def test_partial_video_start_build_promotes_under_lock_when_current(self):
        manifest_a = self._manifest(self.seg_a_file, "seg_0001_a")
        store.write_manifest(self.root, manifest_a)

        with mock.patch.object(partial_video.rules, "visible_frames", return_value=4):
            rec, building, note = partial_video.start_build(
                self.root, self.name, self.parsed, manifest_a, {0}, (), 18
            )
            self.assertIsNone(rec)
            self.assertTrue(building)
            self.assertEqual(note, "")
            partial_video.wait(self.root, timeout=5)

        live_partial = os.path.join(self.root, f"{self.name}_partial.mp4")
        self.assertTrue(os.path.isfile(live_partial))
        self.assertGreater(os.path.getsize(live_partial), 0)
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["partial_video"]["file"], f"{self.name}_partial.mp4")
        self.assertEqual(latest["partial_video"]["rendered"], 1)
        self.assertEqual(latest["partial_video"]["boxes"], 2)
        self._assert_no_temps()

    def test_manifest_write_failure_restores_existing_recorded_partial_mp4_start_build(self):
        manifest_a = self._manifest(self.seg_a_file, "seg_0001_a")
        live_partial = os.path.join(self.root, f"{self.name}_partial.mp4")
        Path(live_partial).write_bytes(b"committed-partial-mp4-v1")
        manifest_a["partial_video"] = {
            "file": f"{self.name}_partial.mp4",
            "sources": "partial-fp-old-committed",
            "rendered": 1,
            "boxes": 2,
        }
        store.write_manifest(self.root, manifest_a)

        with mock.patch.object(partial_video.rules, "visible_frames", return_value=4), \
                mock.patch.object(store, "write_manifest", side_effect=OSError("manifest write failed")):
            rec, building, note = partial_video.start_build(
                self.root, self.name, self.parsed, manifest_a, {0}, (), 18
            )
            self.assertIsNone(rec)
            self.assertTrue(building)
            self.assertEqual(note, "")
            partial_video.wait(self.root, timeout=5)

        # Previous committed partial MP4 bytes and manifest record must remain intact.
        self.assertTrue(os.path.isfile(live_partial))
        self.assertEqual(Path(live_partial).read_bytes(), b"committed-partial-mp4-v1")
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["partial_video"]["file"], f"{self.name}_partial.mp4")
        self.assertEqual(latest["partial_video"]["sources"], "partial-fp-old-committed")
        self.assertIn("manifest write failed", partial_video.state(self.root)["error"])
        self._assert_no_temps()

    def test_manifest_write_failure_restores_existing_recorded_partial_mp4_sync_build(self):
        manifest_a = self._manifest(self.seg_a_file, "seg_0001_a")
        live_partial = os.path.join(self.root, f"{self.name}_partial.mp4")
        Path(live_partial).write_bytes(b"committed-partial-mp4-v1")
        manifest_a["partial_video"] = {
            "file": f"{self.name}_partial.mp4",
            "sources": "partial-fp-old-committed",
            "rendered": 1,
            "boxes": 2,
        }
        store.write_manifest(self.root, manifest_a)

        with mock.patch.object(partial_video.rules, "visible_frames", return_value=4), \
                mock.patch.object(store, "write_manifest", side_effect=OSError("manifest write failed")):
            with self.assertRaisesRegex(OSError, "manifest write failed"):
                partial_video.build(self.root, self.name, self.parsed, manifest_a, {0}, (), 18)

        self.assertTrue(os.path.isfile(live_partial))
        self.assertEqual(Path(live_partial).read_bytes(), b"committed-partial-mp4-v1")
        latest = store.load_manifest(self.root)
        self.assertEqual(latest["partial_video"]["file"], f"{self.name}_partial.mp4")
        self.assertEqual(latest["partial_video"]["sources"], "partial-fp-old-committed")
        self.assertEqual(manifest_a["partial_video"]["sources"], "partial-fp-old-committed")
        self._assert_no_temps()

    def test_concurrent_partial_two_build_interleaving_preserves_final_manifest_clip(self):
        manifest_a = self._manifest(self.seg_a_file, "seg_0001_a")
        live_partial = os.path.join(self.root, f"{self.name}_partial.mp4")
        Path(live_partial).write_bytes(b"committed-partial-mp4-v0")
        manifest_a["partial_video"] = {
            "file": f"{self.name}_partial.mp4",
            "sources": "partial-fp-old-v0",
            "rendered": 1,
            "boxes": 2,
        }
        store.write_manifest(self.root, manifest_a)

        a_in_prune = threading.Event()
        release_a_prune = threading.Event()
        b_encoded = threading.Event()
        b_wrote_manifest = threading.Event()
        committed_files = []
        b_result = {}

        real_prune = partial_video._prune_video_files
        real_write_manifest = store.write_manifest
        real_build_full_video = media.build_full_video
        lock_state = threading.Lock()
        first_prune_seen = {"done": False}
        b_tid = {"id": None}

        def tracked_build(*args, **kwargs):
            result = real_build_full_video(*args, **kwargs)
            if threading.get_ident() == b_tid["id"]:
                b_encoded.set()
            return result

        def tracked_write_manifest(folder, data, *args, **kwargs):
            res = real_write_manifest(folder, data, *args, **kwargs)
            file_name = (data.get("partial_video") or {}).get("file")
            if file_name:
                with lock_state:
                    committed_files.append(file_name)
            if threading.get_ident() == b_tid["id"]:
                b_wrote_manifest.set()
            return res

        def paused_first_prune(*args, **kwargs):
            should_pause = False
            with lock_state:
                if not first_prune_seen["done"]:
                    first_prune_seen["done"] = True
                    should_pause = True
            if should_pause:
                a_in_prune.set()
                self.assertTrue(release_a_prune.wait(timeout=5))
            return real_prune(*args, **kwargs)

        def run_sync_b():
            b_tid["id"] = threading.get_ident()
            try:
                manifest_b = self._manifest(self.seg_a_file, "seg_0001_a")
                manifest_b["partial_video"] = dict(manifest_a["partial_video"])
                b_result["rec"], b_result["note"] = partial_video.build(
                    self.root, self.name, self.parsed, manifest_b, {0}, (), 18
                )
            except BaseException as exc:
                b_result["error"] = exc

        with mock.patch.object(partial_video.rules, "visible_frames", return_value=4), \
                mock.patch.object(media, "build_full_video", side_effect=tracked_build), \
                mock.patch.object(store, "write_manifest", side_effect=tracked_write_manifest), \
                mock.patch.object(partial_video, "_prune_video_files", side_effect=paused_first_prune):
            rec, building, note = partial_video.start_build(
                self.root, self.name, self.parsed, manifest_a, {0}, (), 18
            )
            self.assertIsNone(rec)
            self.assertTrue(building)
            self.assertEqual(note, "")
            self.assertTrue(a_in_prune.wait(timeout=5))

            thread_b = threading.Thread(target=run_sync_b)
            thread_b.start()
            self.assertTrue(b_encoded.wait(timeout=5))
            self.assertFalse(b_wrote_manifest.wait(timeout=0.15))

            release_a_prune.set()
            partial_video.wait(self.root, timeout=5)
            thread_b.join(timeout=5)
            self.assertFalse(thread_b.is_alive())

        self.assertNotIn("error", b_result)
        self.assertIsNotNone(b_result["rec"])
        self.assertEqual(b_result["note"], "")
        self.assertEqual(len(committed_files), 2)
        self.assertNotEqual(committed_files[0], committed_files[1])

        latest = store.load_manifest(self.root)
        final_file = latest["partial_video"]["file"]
        self.assertEqual(final_file, committed_files[1])
        final_path = os.path.join(self.root, final_file)
        self.assertTrue(os.path.isfile(final_path))
        self.assertGreater(os.path.getsize(final_path), 0)

        matching_partial = [
            f for f in os.listdir(self.root)
            if f == f"{self.name}_partial.mp4" or (f.startswith(f"{self.name}_partial_") and f.endswith(".mp4"))
        ]
        self.assertEqual(matching_partial, [final_file])
        self._assert_no_temps()


if __name__ == "__main__":
    unittest.main()
