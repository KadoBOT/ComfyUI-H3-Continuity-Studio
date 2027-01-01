"""Regression guardrail and concurrency tests for per-folder sequence RW lock migration."""

import ast
import asyncio
import copy
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]


def _ensure_optional_stubs():
    """Install lightweight stubs only when ComfyUI / ML / PyAV / aiohttp dependencies are unavailable."""
    installed = {}

    def _add(name, mod):
        if name not in sys.modules:
            sys.modules[name] = mod
            installed[name] = mod

    try:
        import numpy  # noqa: F401
    except ImportError:
        class _FakeArray:
            def __init__(self, shape=()):
                self.shape = shape

            def __sub__(self, other):
                return self

            def __mul__(self, other):
                return self

            def __truediv__(self, other):
                return self

            def __itruediv__(self, other):
                return self

            def __setitem__(self, key, value):
                pass

            def sum(self):
                return 1.0

        np_stub = types.ModuleType("numpy")
        np_stub.uint8 = "uint8"
        np_stub.int16 = "int16"
        np_stub.int32 = "int32"
        np_stub.float32 = "float32"
        np_stub.float64 = "float64"
        np_stub.ndarray = _FakeArray
        np_stub.array = lambda x, dtype=None: _FakeArray()
        np_stub.asarray = lambda x, dtype=None: _FakeArray()
        np_stub.zeros = lambda shape, dtype=None: _FakeArray(shape)
        np_stub.empty = lambda shape, dtype=None: _FakeArray(shape)
        np_stub.arange = lambda *a, **kw: _FakeArray()
        np_stub.kaiser = lambda *a, **kw: _FakeArray()
        np_stub.sinc = lambda *a, **kw: _FakeArray()
        np_stub.linalg = types.SimpleNamespace(inv=lambda m: m)
        _add("numpy", np_stub)

    try:
        import torch  # noqa: F401
    except ImportError:
        torch_stub = types.ModuleType("torch")
        torch_stub.__path__ = []
        torch_stub.uint8 = "uint8"
        torch_stub.float32 = "float32"
        torch_stub.float16 = "float16"
        torch_stub.bfloat16 = "bfloat16"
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
        import av  # noqa: F401
    except ImportError:
        av_stub = types.ModuleType("av")
        av_error = types.ModuleType("av.error")
        av_error.FFmpegError = type("FFmpegError", (Exception,), {})
        av_stub.error = av_error
        _add("av", av_stub)
        _add("av.error", av_error)

    try:
        import safetensors  # noqa: F401
    except ImportError:
        st_stub = types.ModuleType("safetensors")
        st_stub.SafetensorError = type("SafetensorError", (Exception,), {})

        def _fake_safe_open(path, *a, **kw):
            raise FileNotFoundError(path)

        st_stub.safe_open = _fake_safe_open
        st_torch = types.ModuleType("safetensors.torch")
        st_torch.save_file = lambda tensors, path, metadata=None: Path(path).write_bytes(b"safetensors")
        st_stub.torch = st_torch
        _add("safetensors", st_stub)
        _add("safetensors.torch", st_torch)

    try:
        import aiohttp  # noqa: F401
    except ImportError:
        aiohttp_stub = types.ModuleType("aiohttp")
        aiohttp_web = types.ModuleType("aiohttp.web")
        aiohttp_stub.ClientError = type("ClientError", (Exception,), {})
        aiohttp_stub.web = aiohttp_web
        _add("aiohttp", aiohttp_stub)
        _add("aiohttp.web", aiohttp_web)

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
        ("is_within_directory", lambda root, path: os.path.commonpath([os.path.realpath(root), os.path.realpath(path)]) == os.path.realpath(root)),
    ):
        if not hasattr(folder_paths, _attr):
            setattr(folder_paths, _attr, _default)

    try:
        from comfy_api.latest import io as _comfy_io  # noqa: F401
    except ImportError:
        comfy_api = types.ModuleType("comfy_api")
        comfy_api.__path__ = []
        comfy_latest = types.ModuleType("comfy_api.latest")
        comfy_latest.__path__ = []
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
        comfy_io.Video = _DummyInput
        comfy_io.Latent = _DummyInput
        comfy_io.Model = _DummyInput
        comfy_io.Clip = _DummyInput
        comfy_io.Vae = _DummyInput
        comfy_io.Conditioning = _DummyInput
        comfy_io.Mask = _DummyInput
        comfy_io.AnyType = _DummyInput
        comfy_io.Autogrow = types.SimpleNamespace(
            Input=lambda *a, **kw: None,
            TemplateNames=lambda *a, **kw: None,
            TemplatePrefix=lambda *a, **kw: None,
        )
        comfy_io.Hidden = types.SimpleNamespace(
            prompt="PROMPT",
            extra_pnginfo="EXTRA_PNGINFO",
            unique_id="UNIQUE_ID",
        )
        comfy_ui.PreviewVideo = lambda *a, **kw: None
        comfy_ui.PreviewImage = lambda *a, **kw: None
        comfy_ui.SavedResult = lambda *a, **kw: None
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        input_impl.__path__ = []
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
        video_types.set_video_color_properties = lambda *a, **kw: None
        video_types.video_stream_color_space = lambda *a, **kw: "sRGB"
        input_impl.video_types = video_types
        comfy_latest._input_impl = input_impl
        comfy_latest.io = comfy_io
        comfy_latest.ui = comfy_ui
        comfy_api.latest = comfy_latest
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
        import comfy.model_management  # noqa: F401
    except ImportError:
        comfy_pkg = types.ModuleType("comfy")
        comfy_pkg.__path__ = []
        comfy_mm = types.ModuleType("comfy.model_management")
        comfy_mm.throw_exception_if_processing_interrupted = lambda: None
        comfy_mm.processing_interrupted = lambda: False
        comfy_nt = types.ModuleType("comfy.nested_tensor")
        comfy_nt.NestedTensor = type("NestedTensor", (), {"__init__": lambda self, *a, **kw: None})
        comfy_utils = types.ModuleType("comfy.utils")
        comfy_pkg.model_management = comfy_mm
        comfy_pkg.nested_tensor = comfy_nt
        comfy_pkg.utils = comfy_utils
        _add("comfy", comfy_pkg)
        _add("comfy.model_management", comfy_mm)
        _add("comfy.nested_tensor", comfy_nt)
        _add("comfy.utils", comfy_utils)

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

    return installed


_STUBS = {}
_PRE_EXISTING_H3_MODULES = set()
box_checks = None
nodes = None
project_store = None
stacks = None
store = None
story_backend = None
story_check = None
story_writer = None
projects = None


def setUpModule():
    global _STUBS, _PRE_EXISTING_H3_MODULES
    global box_checks, nodes, project_store, stacks, store, story_backend, story_check, story_writer, projects
    _PRE_EXISTING_H3_MODULES = {name for name in sys.modules if name == "h3_continuity" or name.startswith("h3_continuity.")}
    _STUBS = _ensure_optional_stubs()
    from h3_continuity import (
        box_checks as _box_checks,
        nodes as _nodes,
        project_store as _project_store,
        stacks as _stacks,
        store as _store,
        story_backend as _story_backend,
        story_check as _story_check,
        story_writer as _story_writer,
    )
    from h3_continuity.agent_api import projects as _projects

    box_checks = _box_checks
    nodes = _nodes
    project_store = _project_store
    stacks = _stacks
    store = _store
    story_backend = _story_backend
    story_check = _story_check
    story_writer = _story_writer
    projects = _projects


def tearDownModule():
    if _STUBS:
        for name in list(sys.modules):
            if (name == "h3_continuity" or name.startswith("h3_continuity.")) and name not in _PRE_EXISTING_H3_MODULES:
                sys.modules.pop(name, None)
        for name in list(_STUBS):
            sys.modules.pop(name, None)
        _STUBS.clear()


def _native_fixture(project_id="proj-lock", seq_name="seq-alpha"):
    line = {
        "version": 1,
        "story": {"title": "Lock Study", "premise": "Rain on neon.", "rules": "", "template": "", "idea_images": []},
        "boxes": [{"id": "b1", "frames": 22, "prompt": "Old prompt", "seed": 42}],
    }
    fields = {
        "name": seq_name,
        "project_id": project_id,
        "timeline": json.dumps(line),
        "width": 768,
        "height": 448,
        "context_frames": 39,
        "carry_audio": True,
        "ref_image_size": "match",
        "audio_context_frames": 0,
        "pin_target_audio": False,
    }

    def _node(identity, kind, values):
        return {
            "id": identity,
            "type": kind,
            "inputs": [{"name": name, "widget": {"name": name}} for name in values],
            "widgets_values": list(values.values()),
        }

    ui = {"id": "graph-lock", "nodes": [_node(2, "H3C_Timeline", fields)], "links": []}
    api = {
        "2": {"class_type": "H3C_Timeline", "inputs": copy.deepcopy(fields)},
        "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["2", 3]}},
    }
    return ui, api


class SequenceLockGuardrailTest(unittest.TestCase):
    def test_no_internal_sequence_lock_references_outside_nodes(self):
        pkg_root = REPO_ROOT / "h3_continuity"
        offenders = []
        for py_file in sorted(pkg_root.rglob("*.py")):
            rel = py_file.relative_to(REPO_ROOT).as_posix()
            if rel == "h3_continuity/nodes.py":
                continue
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id == "SEQUENCE_LOCK":
                    offenders.append(f"{rel}:{node.lineno} (Name SEQUENCE_LOCK)")
                elif isinstance(node, ast.Attribute) and node.attr == "SEQUENCE_LOCK":
                    offenders.append(f"{rel}:{node.lineno} (Attribute .SEQUENCE_LOCK)")
                elif isinstance(node, ast.alias) and node.name == "SEQUENCE_LOCK":
                    offenders.append(f"{rel}:{node.lineno} (Import SEQUENCE_LOCK)")
        self.assertEqual(
            offenders,
            [],
            "Internal modules under h3_continuity/ must use per-folder sequence_lock()/sequence_read_lock(), "
            f"not legacy SEQUENCE_LOCK: {offenders}",
        )

    def test_legacy_sequence_lock_exported_and_empty_folder_fallback_preserved(self):
        self.assertTrue(hasattr(nodes, "SEQUENCE_LOCK"))
        self.assertIs(nodes.sequence_lock(""), nodes.SEQUENCE_LOCK)
        self.assertIs(nodes.sequence_read_lock(""), nodes.SEQUENCE_LOCK)


class ProjectsLockConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(mock.patch.stopall)
        self.root = Path(self.tmp.name)
        self.seq_root = self.root / "output" / "h3_sequences"
        self.seq_root.mkdir(parents=True, exist_ok=True)
        mock.patch("folder_paths.get_system_user_directory", side_effect=lambda name="system": str(self.root / name)).start()
        mock.patch("folder_paths.get_user_directory", return_value=str(self.root / "user")).start()
        mock.patch("folder_paths.get_output_directory", return_value=str(self.root / "output")).start()
        mock.patch("h3_continuity.nodes.sequences_root", return_value=str(self.seq_root)).start()
        self.target = {"kind": "native", "project_id": "proj-lock", "timeline_node": "2"}
        self.ui, self.api = _native_fixture("proj-lock", "seq-alpha")

    def test_register_blocks_while_same_folder_sequence_lock_held(self):
        folder_a = store.sequence_dir(str(self.seq_root), "seq-alpha")
        folder_b = store.sequence_dir(str(self.seq_root), "seq-beta")

        # Holding another sequence's lock must NOT block register on seq-alpha.
        with nodes.sequence_lock(folder_b):
            first = projects.register(self.target, self.ui, self.api)
            self.assertEqual(first["target"]["project_id"], "proj-lock")

        # Holding seq-alpha's lock MUST block register until released.
        writer_acquired = threading.Event()
        release_writer = threading.Event()
        register_done = threading.Event()
        errors = []

        def _hold_writer():
            with nodes.sequence_lock(folder_a):
                writer_acquired.set()
                release_writer.wait(timeout=5.0)

        def _run_register():
            try:
                projects.register(self.target, self.ui, self.api, expected_revision=first["revision"])
            except BaseException as exc:
                errors.append(exc)
            finally:
                register_done.set()

        t_writer = threading.Thread(target=_hold_writer, daemon=True)
        t_writer.start()
        self.assertTrue(writer_acquired.wait(timeout=2.0))

        t_reg = threading.Thread(target=_run_register, daemon=True)
        t_reg.start()
        self.assertFalse(register_done.wait(timeout=0.15), "projects.register must block while sequence_lock(folder) is held")

        release_writer.set()
        self.assertTrue(register_done.wait(timeout=5.0), "projects.register should finish once sequence_lock(folder) is released")
        t_writer.join(timeout=2.0)
        t_reg.join(timeout=2.0)
        self.assertEqual(errors, [])

    def test_save_blocks_while_same_folder_sequence_lock_held_and_retries_on_sequence_change(self):
        folder_a = store.sequence_dir(str(self.seq_root), "seq-alpha")
        folder_b = store.sequence_dir(str(self.seq_root), "seq-beta")
        registered = projects.register(self.target, self.ui, self.api)
        doc = json.loads(registered["document_json"])
        doc["timeline"]["boxes"][0]["prompt"] = "Updated under lock"

        # Holding another sequence's lock must NOT block save on seq-alpha.
        with nodes.sequence_lock(folder_b):
            saved = projects.save(self.target, registered["revision"], copy.deepcopy(doc))
        self.assertEqual(json.loads(saved["document_json"])["timeline"]["boxes"][0]["prompt"], "Updated under lock")

        # Holding seq-alpha's lock MUST block save until released.
        writer_acquired = threading.Event()
        release_writer = threading.Event()
        save_done = threading.Event()
        errors = []

        doc2 = json.loads(saved["document_json"])
        doc2["timeline"]["boxes"][0]["prompt"] = "Second update"

        def _hold_writer():
            with nodes.sequence_lock(folder_a):
                writer_acquired.set()
                release_writer.wait(timeout=5.0)

        def _run_save():
            try:
                projects.save(self.target, saved["revision"], doc2)
            except BaseException as exc:
                errors.append(exc)
            finally:
                save_done.set()

        t_writer = threading.Thread(target=_hold_writer, daemon=True)
        t_writer.start()
        self.assertTrue(writer_acquired.wait(timeout=2.0))

        t_save = threading.Thread(target=_run_save, daemon=True)
        t_save.start()
        self.assertFalse(save_done.wait(timeout=0.15), "projects.save must block while sequence_lock(folder) is held")

        release_writer.set()
        self.assertTrue(save_done.wait(timeout=5.0), "projects.save should finish once sequence_lock(folder) is released")
        t_writer.join(timeout=2.0)
        t_save.join(timeout=2.0)
        self.assertEqual(errors, [])

        # Retry check: if the resolved sequence name changes between peek and acquiring both locks,
        # save() must retry and acquire sequence_lock for the new sequence folder.
        latest = projects.read(self.target)
        doc3 = json.loads(latest["document_json"])
        doc3["timeline"]["boxes"][0]["prompt"] = "After sequence rename"
        locked_folders = []
        real_seq_lock = nodes.sequence_lock
        mutated = {"done": False}

        def _spy_seq_lock(folder):
            locked_folders.append(folder)
            if not mutated["done"]:
                mutated["done"] = True
                # Simulate concurrent sequence change before save re-checks inside both locks.
                with project_store.LOCK:
                    cur = project_store.load_current("proj-lock")
                    project_store.save_current(
                        "proj-lock",
                        title=cur["title"],
                        sequence="seq-beta",
                        timeline=cur["timeline"],
                        story_settings=cur.get("story_settings") or {},
                    )
            return real_seq_lock(folder)

        with mock.patch.object(nodes, "sequence_lock", side_effect=_spy_seq_lock):
            # Because the simulated concurrent write bumped project revision by 1, save retries on seq-beta
            # and then hits revision_conflict under seq-beta's lock.
            with self.assertRaises(projects.APIError) as ctx:
                projects.save(self.target, latest["revision"], doc3)
            self.assertEqual(ctx.exception.code, "revision_conflict")

        self.assertEqual(locked_folders, [folder_a, folder_b])

    def test_register_and_save_acquire_sequence_lock_before_project_store_lock(self):
        events = []
        real_seq_lock = nodes.sequence_lock
        real_ps_lock = project_store.LOCK

        class _TrackingLock:
            def __init__(self, inner, label):
                self._inner = inner
                self._label = label

            def __enter__(self):
                self._inner.__enter__()
                events.append(("enter", self._label))
                return self

            def __exit__(self, exc_type, exc, tb):
                events.append(("exit", self._label))
                return self._inner.__exit__(exc_type, exc, tb)

        def _wrapped_seq_lock(folder):
            return _TrackingLock(real_seq_lock(folder), "seq")

        tracked_ps = _TrackingLock(real_ps_lock, "ps")

        def _assert_seq_always_acquired_before_ps(ev_list):
            ps_depth = 0
            seq_depth = 0
            saw_seq_then_ps = False
            for kind, label in ev_list:
                if kind == "enter" and label == "seq":
                    self.assertEqual(ps_depth, 0, f"sequence_lock acquired while holding project_store.LOCK: {ev_list}")
                    seq_depth += 1
                elif kind == "exit" and label == "seq":
                    seq_depth -= 1
                elif kind == "enter" and label == "ps":
                    if seq_depth > 0:
                        saw_seq_then_ps = True
                    ps_depth += 1
                elif kind == "exit" and label == "ps":
                    ps_depth -= 1
            self.assertEqual((seq_depth, ps_depth), (0, 0))
            self.assertTrue(saw_seq_then_ps, f"Expected sequence_lock to be held while acquiring project_store.LOCK: {ev_list}")

        with mock.patch.object(nodes, "sequence_lock", side_effect=_wrapped_seq_lock), \
             mock.patch.object(project_store, "LOCK", tracked_ps):
            reg = projects.register(self.target, self.ui, self.api)
            _assert_seq_always_acquired_before_ps(events)

            events.clear()
            doc = json.loads(reg["document_json"])
            doc["timeline"]["boxes"][0]["prompt"] = "Lock order check"
            projects.save(self.target, reg["revision"], doc)
            _assert_seq_always_acquired_before_ps(events)


class StoryWriterAndCheckReadLockConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(mock.patch.stopall)
        self.root = Path(self.tmp.name)
        self.seq_root = self.root / "output" / "h3_sequences"
        self.seq_a = self.seq_root / "seq-a"
        self.seq_b = self.seq_root / "seq-b"
        self.seq_a.mkdir(parents=True, exist_ok=True)
        self.seq_b.mkdir(parents=True, exist_ok=True)
        mock.patch("folder_paths.get_system_user_directory", side_effect=lambda name="system": str(self.root / name)).start()
        mock.patch("folder_paths.get_user_directory", return_value=str(self.root / "user")).start()
        mock.patch("folder_paths.get_output_directory", return_value=str(self.root / "output")).start()
        mock.patch("h3_continuity.nodes.sequences_root", return_value=str(self.seq_root)).start()

        (self.seq_a / "seg_0001.mp4").write_bytes(b"fake-mp4-1")
        (self.seq_a / "seg_0002.mp4").write_bytes(b"fake-mp4-2")
        manifest = {
            "version": 1,
            "name": "seq-a",
            "segments": [
                {
                    "index": 1,
                    "stem": "seg_0001",
                    "frames": 56,
                    "context_frames": 0,
                    "played": 56,
                    "timeline": {"box": "b1"},
                    "video": {"file": "seg_0001.mp4", "fps": 24, "width": 64, "height": 36, "frames": 56},
                },
                {
                    "index": 2,
                    "stem": "seg_0002",
                    "frames": 56,
                    "context_frames": 0,
                    "played": 56,
                    "timeline": {"box": "b2"},
                    "video": {"file": "seg_0002.mp4", "fps": 24, "width": 64, "height": 36, "frames": 56},
                },
            ],
            "takes": [],
        }
        (self.seq_a / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    def _assert_read_lock_semantics(self, entered: threading.Event, release: threading.Event, folder_a: str, folder_b: str):
        """While a worker is paused inside its read-lock window on folder_a:
        - A writer on folder_a MUST block until release.
        - A concurrent reader on folder_a MUST succeed immediately.
        - A writer on folder_b MUST succeed immediately.
        """
        self.assertTrue(entered.wait(timeout=3.0), "Worker never entered read-locked hook")

        # Concurrent reader on same folder must not block.
        reader_ok = threading.Event()

        def _reader():
            with nodes.sequence_read_lock(folder_a):
                reader_ok.set()

        t_reader = threading.Thread(target=_reader, daemon=True)
        t_reader.start()
        self.assertTrue(reader_ok.wait(timeout=1.0), "Concurrent reader on same folder should not block")
        t_reader.join(timeout=1.0)

        # Concurrent writer on unrelated folder must not block.
        other_writer_ok = threading.Event()

        def _other_writer():
            with nodes.sequence_lock(folder_b):
                other_writer_ok.set()

        t_other = threading.Thread(target=_other_writer, daemon=True)
        t_other.start()
        self.assertTrue(other_writer_ok.wait(timeout=1.0), "Writer on different folder should not block")
        t_other.join(timeout=1.0)

        # Writer on same folder MUST block while read lock is held.
        writer_acquired = threading.Event()

        def _same_writer():
            with nodes.sequence_lock(folder_a):
                writer_acquired.set()

        t_writer = threading.Thread(target=_same_writer, daemon=True)
        t_writer.start()
        self.assertFalse(writer_acquired.wait(timeout=0.15), "Writer on same folder must block while sequence_read_lock is held")

        # Releasing the paused hook should allow the read lock to exit and the writer to proceed.
        release.set()
        self.assertTrue(writer_acquired.wait(timeout=3.0), "Writer should acquire lock once read window finishes")
        t_writer.join(timeout=2.0)

    def test_story_writer_expand_clip_holds_sequence_read_lock_and_releases_before_llm(self):
        folder_a = store.sequence_dir(str(self.seq_root), "seq-a")
        folder_b = store.sequence_dir(str(self.seq_root), "seq-b")
        tl = {
            "version": 1,
            "prompt": "Noir alley",
            "boxes": [{"id": "b1", "frames": 56, "prompt": "Rain falls.", "seed": 1}],
        }
        entered = threading.Event()
        release = threading.Event()
        real_resolve = story_writer._resolve_clip_active_display_media
        writer_free_during_llm = []

        def _paused_resolve(*args, **kwargs):
            entered.set()
            release.wait(timeout=5.0)
            return real_resolve(*args, **kwargs)

        async def _fake_call_backend(*args, **kwargs):
            # Must NOT hold sequence_read_lock across LLM call: a writer on another thread can acquire immediately.
            acquired = threading.Event()

            def _try_write():
                with nodes.sequence_lock(folder_a):
                    acquired.set()

            t = threading.Thread(target=_try_write, daemon=True)
            t.start()
            writer_free_during_llm.append(acquired.wait(timeout=1.0))
            t.join(timeout=1.0)
            return json.dumps({"prompt": "Updated rain shot.", "beat": "Rain", "ending_summary": "Wet alley."})

        result_holder = {}
        errors = []

        def _run():
            try:
                with mock.patch.object(story_writer, "_resolve_clip_active_display_media", side_effect=_paused_resolve), \
                     mock.patch.object(story_writer, "_call_backend", side_effect=_fake_call_backend):
                    result_holder["res"] = asyncio.run(
                        story_writer.expand_clip(
                            tl,
                            "b1",
                            instruction="Highlight the puddle.",
                            visual_boxes=[{"id": 1, "note": "Brighter", "keyframes": [{"frame": 10, "bbox": [0.1, 0.1, 0.2, 0.2]}]}],
                            backend_ctx={"sequence": "seq-a"},
                        )
                    )
            except BaseException as exc:
                errors.append(exc)

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        self._assert_read_lock_semantics(entered, release, folder_a, folder_b)
        t.join(timeout=5.0)
        self.assertEqual(errors, [])
        self.assertTrue(writer_free_during_llm and all(writer_free_during_llm))

    def test_story_writer_draft_chunk_edit_holds_sequence_read_lock_and_releases_before_llm(self):
        folder_a = store.sequence_dir(str(self.seq_root), "seq-a")
        folder_b = store.sequence_dir(str(self.seq_root), "seq-b")
        tl = {
            "version": 1,
            "prompt": "Noir alley",
            "boxes": [{"id": "b1", "frames": 56, "prompt": "Rain falls.", "seed": 1}],
        }
        entered = threading.Event()
        release = threading.Event()
        real_base = story_writer._resolve_clip_base_entry
        writer_free_during_llm = []

        def _paused_base(*args, **kwargs):
            entered.set()
            release.wait(timeout=5.0)
            return real_base(*args, **kwargs)

        async def _fake_call_backend(*args, **kwargs):
            acquired = threading.Event()

            def _try_write():
                with nodes.sequence_lock(folder_a):
                    acquired.set()

            t = threading.Thread(target=_try_write, daemon=True)
            t.start()
            writer_free_during_llm.append(acquired.wait(timeout=1.0))
            t.join(timeout=1.0)
            return json.dumps({
                "prompt": "Patch neon sign.",
                "exit_mode": "keep_ending",
                "audio_mode": "keep_original",
                "loosen_ref": False,
                "note": "Done.",
            })

        errors = []

        def _run():
            try:
                with mock.patch.object(story_writer, "_resolve_clip_base_entry", side_effect=_paused_base), \
                     mock.patch.object(story_writer, "_call_backend", side_effect=_fake_call_backend):
                    asyncio.run(
                        story_writer.draft_chunk_edit(
                            tl,
                            "b1",
                            in_frame=8,
                            out_frame=32,
                            instruction="Make neon brighter.",
                            backend_ctx={"sequence": "seq-a"},
                        )
                    )
            except BaseException as exc:
                errors.append(exc)

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        self._assert_read_lock_semantics(entered, release, folder_a, folder_b)
        t.join(timeout=5.0)
        self.assertEqual(errors, [])
        self.assertTrue(writer_free_during_llm and all(writer_free_during_llm))

    def test_story_writer_draft_bridge_prompt_holds_sequence_read_lock_and_releases_before_llm(self):
        folder_a = store.sequence_dir(str(self.seq_root), "seq-a")
        folder_b = store.sequence_dir(str(self.seq_root), "seq-b")
        tl = {
            "version": 1,
            "prompt": "Noir alley",
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Clip 1", "seed": 1, "cut": False},
                {"id": "b2", "frames": 56, "prompt": "Clip 2", "seed": 2, "cut": True},
            ],
        }
        entered = threading.Event()
        release = threading.Event()
        writer_free_during_llm = []

        def _paused_extract(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                release.wait(timeout=5.0)
            return [], "base segment"

        async def _fake_call_backend(*args, **kwargs):
            acquired = threading.Event()

            def _try_write():
                with nodes.sequence_lock(folder_a):
                    acquired.set()

            t = threading.Thread(target=_try_write, daemon=True)
            t.start()
            writer_free_during_llm.append(acquired.wait(timeout=1.0))
            t.join(timeout=1.0)
            return json.dumps({"prompt": "Smooth camera pan.", "note": "Bridged."})

        errors = []

        def _run():
            try:
                with mock.patch.object(story_writer, "_extract_bridge_edge_keyframes", side_effect=_paused_extract), \
                     mock.patch.object(story_writer, "_call_backend", side_effect=_fake_call_backend):
                    asyncio.run(
                        story_writer.draft_bridge_prompt(
                            tl,
                            "b1",
                            "b2",
                            backend_ctx={"sequence": "seq-a"},
                        )
                    )
            except BaseException as exc:
                errors.append(exc)

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        self._assert_read_lock_semantics(entered, release, folder_a, folder_b)
        t.join(timeout=5.0)
        self.assertEqual(errors, [])
        self.assertTrue(writer_free_during_llm and all(writer_free_during_llm))

    def test_story_check_read_holds_sequence_read_lock_across_manifest_stacks_and_box_checks(self):
        folder_a = store.sequence_dir(str(self.seq_root), "seq-a")
        folder_b = store.sequence_dir(str(self.seq_root), "seq-b")
        tl_doc = {
            "version": 1,
            "prompt": "Noir alley",
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Clip 1", "seed": 1, "trim_in": 4},
            ],
        }
        prompt = {
            "2": {
                "class_type": "H3C_Timeline",
                "inputs": {
                    "name": "seq-a",
                    "timeline": json.dumps(tl_doc),
                },
            }
        }

        for hook_name, target_obj, attr in (
            ("load_manifest", store, "load_manifest"),
            ("_resolve_base_entry", stacks, "_resolve_base_entry"),
            ("stacks.current", stacks, "current"),
            ("box_checks.load", box_checks, "load"),
        ):
            with self.subTest(hook=hook_name):
                entered = threading.Event()
                release = threading.Event()
                real_fn = getattr(target_obj, attr)
                errors = []
                ctx_holder = {}

                def _paused_hook(*args, _real=real_fn, _entered=entered, _release=release, **kwargs):
                    if not _entered.is_set():
                        _entered.set()
                        _release.wait(timeout=5.0)
                    return _real(*args, **kwargs)

                def _run_read():
                    try:
                        with mock.patch.object(target_obj, attr, side_effect=_paused_hook), \
                             mock.patch.object(story_backend, "load_ai_settings", return_value={}):
                            ctx_holder["ctx"] = story_check.read(prompt, sequence="seq-a")
                    except BaseException as exc:
                        errors.append(exc)

                t = threading.Thread(target=_run_read, daemon=True)
                t.start()
                self._assert_read_lock_semantics(entered, release, folder_a, folder_b)
                t.join(timeout=5.0)
                self.assertEqual(errors, [])
                self.assertEqual(ctx_holder["ctx"].boxes, ["b1"])

                # Confirm read lock is released after story_check.read returns.
                post_writer = threading.Event()

                def _post_write():
                    with nodes.sequence_lock(folder_a):
                        post_writer.set()

                tw = threading.Thread(target=_post_write, daemon=True)
                tw.start()
                self.assertTrue(post_writer.wait(timeout=1.0))
                tw.join(timeout=1.0)


if __name__ == "__main__":
    unittest.main()
