"""Concurrency and locking unit tests for `h3_continuity.scene_lora.get_or_adapt_scene_lora`."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

_HAS_DEPS = (
    importlib.util.find_spec("torch") is not None
    and importlib.util.find_spec("safetensors") is not None
)


def _ensure_comfy_stubs() -> dict[str, types.ModuleType]:
    """Install minimal ComfyUI module stubs only when running outside a ComfyUI checkout."""
    installed: dict[str, types.ModuleType] = {}

    def _add(name: str, mod: types.ModuleType) -> None:
        if name not in sys.modules:
            sys.modules[name] = mod
            installed[name] = mod

    try:
        import folder_paths  # noqa: F401
    except ImportError:
        fp = types.ModuleType("folder_paths")
        fp.get_output_directory = lambda: tempfile.gettempdir()
        fp.get_temp_directory = lambda: tempfile.gettempdir()
        fp.get_input_directory = lambda: tempfile.gettempdir()
        fp.get_user_directory = lambda: tempfile.gettempdir()
        fp.get_system_user_directory = lambda name="system": os.path.join(tempfile.gettempdir(), name)
        fp.get_directory_by_type = lambda kind: tempfile.gettempdir()
        _add("folder_paths", fp)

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
        for attr in (
            "String",
            "Int",
            "Float",
            "Boolean",
            "Combo",
            "Image",
            "Audio",
            "Latent",
            "Model",
            "Conditioning",
            "Vae",
            "AnyType",
        ):
            setattr(comfy_io, attr, _DummyInput)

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
        import aiohttp  # noqa: F401
    except ImportError:
        aiohttp_stub = types.ModuleType("aiohttp")
        aiohttp_stub.ClientError = type("ClientError", (Exception,), {})
        _add("aiohttp", aiohttp_stub)

    return installed


_STUBS: dict[str, types.ModuleType] = {}

if _HAS_DEPS:
    import torch

    _STUBS = _ensure_comfy_stubs()
    from h3_continuity import nodes, scene_lora, store


def tearDownModule() -> None:
    for name in list(_STUBS):
        sys.modules.pop(name, None)


def _make_dummy_model(*, load_device=None):
    class _DummyDiffusionModel(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            attn = torch.nn.Module()
            out_proj = torch.nn.Linear(8, 8, bias=False)
            with torch.no_grad():
                out_proj.weight.fill_(0.125)
            attn.out_proj = out_proj
            block = torch.nn.Module()
            block.attn = attn
            self.blocks = torch.nn.ModuleList(
                [block if i == 24 else torch.nn.Module() for i in range(25)]
            )

    core = types.SimpleNamespace(
        diffusion_model=_DummyDiffusionModel(),
        latent_format=None,
        current_patcher=None,
    )
    return types.SimpleNamespace(
        model=core,
        load_device=load_device,
        is_dynamic=lambda: False,
    )


def _make_dummy_adapter(rank: int = 4, value: float = 0.25, metadata: dict | None = None):
    down = torch.full((rank, 8), value, dtype=torch.float32)
    up = torch.full((8, rank), value * 2.0, dtype=torch.float32)
    return scene_lora.SceneLoRAAdapter(
        layers={"blocks.24.attn.out_proj": (down, up)},
        rank=rank,
        alpha=float(rank),
        metadata=dict(metadata or {}),
    )


def _write_root_segment(
    folder: str,
    *,
    box_id: str = "b1",
    seed: int = 42,
    fill_value: float = 1.0,
    created: str = "2026-12-30T12:00:01",
    mtime_ns: int | None = None,
    index: int = 1,
    append: bool = False,
) -> tuple[dict, object]:
    os.makedirs(folder, exist_ok=True)
    video = torch.full((1, 24, 5, 4, 4), float(fill_value), dtype=torch.float32)
    audio = torch.zeros((1, 32, 2, 37), dtype=torch.float32)
    entry = {
        "index": index,
        "stem": store.stem(index),
        "frames": 22,
        "context_frames": 0,
        "carried_audio": False,
        "latent_width": int(video.shape[4] * 16),
        "latent_height": int(video.shape[3] * 16),
        "video": None,
        "audio_sample_rate": None,
        "description": f"root {box_id}",
        "created": created,
        "timeline": {"box": box_id, "seed": seed},
    }
    store.save_segment(folder, entry, video, audio, None)
    if mtime_ns is not None:
        os.utime(store._latent_path(folder, entry), ns=(mtime_ns, mtime_ns))
    manifest = store.load_manifest(folder)
    if append:
        existing = [e for e in manifest.get("segments", []) if e.get("index") != index]
        manifest["segments"] = existing + [entry]
    else:
        manifest["segments"] = [entry]
    store.write_manifest(folder, manifest)

    seg = nodes.SegmentPlan(
        sequence=nodes.SequenceRef("seq", folder, index + 1, entry, None, None),
        context_frames=0,
        carried_ticks=0,
        frames=22,
        latent_size=(4, 4),
        carried_video=None,
        carried_audio=None,
        scene_lora_source={"status": "ready", "root_index": index - 1, "root_box": box_id, "source": entry},
    )
    return entry, seg


@unittest.skipUnless(_HAS_DEPS, "Requires torch and safetensors")
class SceneLoRAPerAnchorLockTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="h3c-scene-lora-locks-")
        with scene_lora._MEM_CACHE_LOCK:
            scene_lora._MEM_CACHE.clear()
        with scene_lora._ANCHOR_LOCKS_GUARD:
            scene_lora._ANCHOR_LOCKS.clear()
        with scene_lora._ANCHOR_ROOT_LOCKS_GUARD:
            scene_lora._ANCHOR_ROOT_LOCKS.clear()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        with scene_lora._MEM_CACHE_LOCK:
            scene_lora._MEM_CACHE.clear()
        with scene_lora._ANCHOR_LOCKS_GUARD:
            scene_lora._ANCHOR_LOCKS.clear()
        with scene_lora._ANCHOR_ROOT_LOCKS_GUARD:
            scene_lora._ANCHOR_ROOT_LOCKS.clear()

    def test_sequence_read_and_write_locks_do_not_block_during_adaptation(self):
        seq_dir = os.path.join(self.tmpdir, "seq_nonblocking")
        _, seg = _write_root_segment(seq_dir)
        model = _make_dummy_model()

        training_started = threading.Event()
        allow_finish = threading.Event()

        def fake_adapt(*args, **kwargs):
            training_started.set()
            self.assertTrue(allow_finish.wait(timeout=5.0), "Test timed out waiting to release training")
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), metadata=kwargs.get("metadata"))

        result_holder = {}
        err_holder = []

        def run_adapt():
            try:
                result_holder["out"] = scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")
            except BaseException as exc:
                err_holder.append(exc)

        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt):
            worker = threading.Thread(target=run_adapt)
            worker.start()
            self.assertTrue(training_started.wait(timeout=3.0), "adapt_scene_lora never started")

            # 1. Studio status poll (`sequence_read_lock`) must complete immediately during training.
            read_done = threading.Event()
            read_segments = []

            def run_reader():
                with nodes.sequence_read_lock(seq_dir):
                    read_segments.append(len(store.load_manifest(seq_dir).get("segments", [])))
                read_done.set()

            reader = threading.Thread(target=run_reader)
            reader.start()
            self.assertTrue(
                read_done.wait(timeout=1.0),
                "sequence_read_lock blocked while adapt_scene_lora was running!",
            )
            reader.join(timeout=1.0)
            self.assertEqual(read_segments, [1])

            # 2. Background full/draft/partial video commit (`sequence_lock`) must also complete immediately.
            write_done = threading.Event()

            def run_writer():
                with nodes.sequence_lock(seq_dir):
                    manifest = store.load_manifest(seq_dir)
                    manifest["partial_video"] = {"file": "seq_partial.mp4", "fingerprint": "abc"}
                    store.write_manifest(seq_dir, manifest)
                write_done.set()

            writer = threading.Thread(target=run_writer)
            writer.start()
            self.assertTrue(
                write_done.wait(timeout=1.0),
                "sequence_lock blocked while adapt_scene_lora was running!",
            )
            writer.join(timeout=1.0)

            allow_finish.set()
            worker.join(timeout=5.0)

        self.assertEqual(err_holder, [])
        adapter, cache_path, was_cached = result_holder["out"]
        self.assertFalse(was_cached)
        self.assertTrue(os.path.isfile(cache_path))
        self.assertEqual(adapter.rank, 4)
        self.assertEqual(store.load_manifest(seq_dir)["partial_video"]["file"], "seq_partial.mp4")
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_sequence_read_lock_held_only_for_root_inputs_and_released_before_gpu_and_training(self):
        seq_dir = os.path.join(self.tmpdir, "seq_lock_scope")
        _, seg = _write_root_segment(seq_dir)
        rw = nodes._rw_lock(seq_dir)

        observed: list[tuple[str, int, object]] = []
        orig_resolve = scene_lora._resolve_root_entry
        orig_load_root = scene_lora._load_clean_root_video

        def record_state(stage: str) -> None:
            with rw._cond:
                observed.append((stage, sum(rw._readers.values()), rw._writer))

        def wrapped_resolve(segment):
            record_state("resolve")
            return orig_resolve(segment)

        def wrapped_load_root(src_dir, root_entry):
            record_state("load_root")
            return orig_load_root(src_dir, root_entry)

        fake_cmm = types.ModuleType("comfy.model_management")

        def fake_load_models_gpu(models, **kwargs):
            record_state("load_models_gpu")

        fake_cmm.load_models_gpu = fake_load_models_gpu
        fake_cmm.soft_empty_cache = lambda: None

        def fake_adapt(*args, **kwargs):
            record_state("adapt")
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), metadata=kwargs.get("metadata"))

        cuda_dev = types.SimpleNamespace(type="cuda")
        model = _make_dummy_model(load_device=cuda_dev)

        fake_comfy = types.ModuleType("comfy")
        fake_comfy.model_management = fake_cmm

        with (
            mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_management": fake_cmm}),
            mock.patch.object(scene_lora, "_resolve_root_entry", side_effect=wrapped_resolve),
            mock.patch.object(scene_lora, "_load_clean_root_video", side_effect=wrapped_load_root),
            mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt),
        ):
            scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")

        self.assertEqual(
            [stage for stage, _, _ in observed],
            ["resolve", "resolve", "load_root", "load_models_gpu", "adapt"],
        )
        self.assertEqual(
            [(readers, writer) for _, readers, writer in observed],
            [(1, None), (1, None), (1, None), (0, None), (0, None)],
        )

    def test_concurrent_same_anchor_trains_once_and_both_callers_receive_valid_adapters(self):
        seq_dir = os.path.join(self.tmpdir, "seq_single_flight")
        _, seg = _write_root_segment(seq_dir)
        model = _make_dummy_model()

        training_started = threading.Event()
        allow_finish = threading.Event()
        call_count = 0
        count_lock = threading.Lock()

        def fake_adapt(*args, **kwargs):
            nonlocal call_count
            with count_lock:
                call_count += 1
            training_started.set()
            self.assertTrue(allow_finish.wait(timeout=5.0))
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), value=0.375, metadata=kwargs.get("metadata"))

        results: list[tuple] = []
        errors: list[BaseException] = []
        res_lock = threading.Lock()

        def run_call():
            try:
                out = scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")
                with res_lock:
                    results.append(out)
            except BaseException as exc:
                with res_lock:
                    errors.append(exc)

        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt):
            t1 = threading.Thread(target=run_call)
            t1.start()
            self.assertTrue(training_started.wait(timeout=3.0))

            t2 = threading.Thread(target=run_call)
            t2.start()

            # Wait until t2 is registered and waiting on the same per-anchor lock entry.
            deadline = threading.Event()
            for _ in range(100):
                with scene_lora._ANCHOR_LOCKS_GUARD:
                    if any(entry.refs >= 2 for entry in scene_lora._ANCHOR_LOCKS.values()):
                        break
                deadline.wait(0.01)

            allow_finish.set()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(call_count, 1)
        self.assertEqual(len(results), 2)
        cached_flags = sorted(r[2] for r in results)
        self.assertEqual(cached_flags, [False, True])
        self.assertEqual(results[0][1], results[1][1])
        for adapter, path, _ in results:
            self.assertIsInstance(adapter, scene_lora.SceneLoRAAdapter)
            self.assertTrue(os.path.isfile(path))
            down, up = adapter.layers["blocks.24.attn.out_proj"]
            self.assertTrue(torch.allclose(down, torch.full_like(down, 0.375)))
            self.assertTrue(torch.allclose(up, torch.full_like(up, 0.75)))
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_distinct_anchor_keys_adapt_concurrently(self):
        seq_dir = os.path.join(self.tmpdir, "seq_distinct_keys")
        _, seg = _write_root_segment(seq_dir)
        model = _make_dummy_model()

        both_in_training = threading.Barrier(2, timeout=3.0)

        def fake_adapt(*args, **kwargs):
            both_in_training.wait()
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), metadata=kwargs.get("metadata"))

        results = {}
        errors = []

        def run_rank(r: int):
            try:
                results[r] = scene_lora.get_or_adapt_scene_lora(model, seg, rank=r, steps=2, blocks="24")
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt):
            t1 = threading.Thread(target=run_rank, args=(4,))
            t2 = threading.Thread(target=run_rank, args=(6,))
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(sorted(results.keys()), [4, 6])
        self.assertNotEqual(results[4][1], results[6][1])
        self.assertFalse(results[4][2])
        self.assertFalse(results[6][2])
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_training_failure_releases_lock_leaves_no_partial_file_and_allows_retry(self):
        seq_dir = os.path.join(self.tmpdir, "seq_failure")
        _, seg = _write_root_segment(seq_dir)
        model = _make_dummy_model()

        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=RuntimeError("simulated training failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated training failure"):
                scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")

        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

        anchors_dir = os.path.join(seq_dir, scene_lora.ANCHORS_DIR)
        if os.path.isdir(anchors_dir):
            self.assertEqual(os.listdir(anchors_dir), [])

        # Subsequent retry for the same anchor key must acquire the lock cleanly and succeed.
        with mock.patch.object(
            scene_lora,
            "adapt_scene_lora",
            side_effect=lambda *a, **kw: _make_dummy_adapter(rank=kw.get("rank", 4), metadata=kw.get("metadata")),
        ):
            adapter, cache_path, was_cached = scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")

        self.assertFalse(was_cached)
        self.assertTrue(os.path.isfile(cache_path))
        self.assertEqual(adapter.rank, 4)
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_save_failure_leaves_no_partial_file_and_skips_pruning(self):
        seq_dir = os.path.join(self.tmpdir, "seq_save_failure")
        _, seg = _write_root_segment(seq_dir)
        model = _make_dummy_model()

        with (
            mock.patch.object(
                scene_lora,
                "adapt_scene_lora",
                side_effect=lambda *a, **kw: _make_dummy_adapter(rank=kw.get("rank", 4), metadata=kw.get("metadata")),
            ),
            mock.patch.object(scene_lora, "save_file", side_effect=OSError("disk full")),
            mock.patch.object(scene_lora, "_prune_old_anchors") as prune_mock,
        ):
            with self.assertRaisesRegex(OSError, "disk full"):
                scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")

        prune_mock.assert_not_called()
        anchors_dir = os.path.join(seq_dir, scene_lora.ANCHORS_DIR)
        if os.path.isdir(anchors_dir):
            self.assertEqual(os.listdir(anchors_dir), [])
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_anchor_lock_registry_normalizes_paths_and_cleans_up_entries(self):
        raw_a = os.path.join(self.tmpdir, "sub", "..", "anchor.safetensors")
        raw_b = os.path.join(self.tmpdir, "anchor.safetensors")

        entered = threading.Event()
        release = threading.Event()
        second_acquired = threading.Event()

        def holder():
            with scene_lora._anchor_lock(raw_a):
                entered.set()
                self.assertTrue(release.wait(timeout=3.0))

        def waiter():
            with scene_lora._anchor_lock(raw_b):
                second_acquired.set()

        t1 = threading.Thread(target=holder)
        t1.start()
        self.assertTrue(entered.wait(timeout=2.0))

        t2 = threading.Thread(target=waiter)
        t2.start()
        self.assertFalse(second_acquired.wait(timeout=0.05), "Normalized equivalent paths must share one lock")

        release.set()
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)
        self.assertTrue(second_acquired.is_set())
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_take_switch_while_waiting_on_anchor_lock_retries_under_new_key(self):
        seq_dir = os.path.join(self.tmpdir, "seq_take_switch_retry")
        entry_a, seg = _write_root_segment(
            seq_dir,
            box_id="b1",
            seed=101,
            fill_value=1.0,
            created="2026-12-30T12:00:01",
        )
        # Exercise dynamic manifest re-resolution (legacy H3C_Continue path); prepared Timeline
        # segments with scene_lora_source fail closed on unarchived take replacement.
        seg.scene_lora_source = None
        model = _make_dummy_model()
        model_key = scene_lora.base_model_identity_key(model, blocks="24")
        stamp_a = store.latent_stamp(seq_dir, entry_a)
        old_cache_path, old_stamp_tag = scene_lora.scene_anchor_path(
            seq_dir,
            "b1",
            stamp_a,
            rank=4,
            steps=2,
            blocks="24",
            model_key=model_key,
        )
        rw = nodes._rw_lock(seq_dir)

        holder_acquired = threading.Event()
        release_holder = threading.Event()
        caller_waiting_on_old_lock = threading.Event()

        def hold_old_anchor_lock():
            with scene_lora._anchor_lock(old_cache_path):
                holder_acquired.set()
                self.assertTrue(release_holder.wait(timeout=5.0))

        orig_anchor_lock = scene_lora._anchor_lock
        acquired_keys: list[str] = []
        keys_lock = threading.Lock()

        def wrapped_anchor_lock(path):
            norm = scene_lora._normalize_anchor_lock_key(path)
            with keys_lock:
                acquired_keys.append(norm)
            if norm == scene_lora._normalize_anchor_lock_key(old_cache_path):
                caller_waiting_on_old_lock.set()
            return orig_anchor_lock(path)

        seen_training: list[dict] = []

        def fake_adapt(diffusion_model, x_root, **kwargs):
            with rw._cond:
                readers = sum(rw._readers.values())
                writer = rw._writer
            seen_training.append(
                {
                    "x_root": x_root.detach().clone(),
                    "metadata": dict(kwargs.get("metadata") or {}),
                    "readers": readers,
                    "writer": writer,
                }
            )
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), value=0.625, metadata=kwargs.get("metadata"))

        result_holder: dict = {}
        err_holder: list[BaseException] = []

        def run_caller():
            try:
                result_holder["out"] = scene_lora.get_or_adapt_scene_lora(
                    model, seg, rank=4, steps=2, blocks="24"
                )
            except BaseException as exc:
                err_holder.append(exc)

        holder = threading.Thread(target=hold_old_anchor_lock)
        holder.start()
        self.assertTrue(holder_acquired.wait(timeout=3.0))

        try:
            with (
                mock.patch.object(scene_lora, "_anchor_lock", side_effect=wrapped_anchor_lock),
                mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt),
            ):
                caller = threading.Thread(target=run_caller)
                caller.start()
                self.assertTrue(caller_waiting_on_old_lock.wait(timeout=3.0))

                # Ensure caller is registered on old_cache_path's ref-counted lock before mutating take.
                norm_old = scene_lora._normalize_anchor_lock_key(old_cache_path)
                wait_ev = threading.Event()
                for _ in range(200):
                    with scene_lora._ANCHOR_LOCKS_GUARD:
                        entry = scene_lora._ANCHOR_LOCKS.get(norm_old)
                        if entry is not None and entry.refs >= 2:
                            break
                    wait_ev.wait(0.005)
                else:
                    self.fail("Caller never registered as waiter on old anchor lock")

                # Perform take switch / rerender replacing the latent at the same path while caller waits.
                with nodes.sequence_lock(seq_dir):
                    entry_b, _ = _write_root_segment(
                        seq_dir,
                        box_id="b1",
                        seed=202,
                        fill_value=2.0,
                        created="2026-12-30T12:00:02",
                        mtime_ns=stamp_a[0] + 1_000_000_000,
                    )
                    stamp_b = store.latent_stamp(seq_dir, entry_b)

                new_cache_path, new_stamp_tag = scene_lora.scene_anchor_path(
                    seq_dir,
                    "b1",
                    stamp_b,
                    rank=4,
                    steps=2,
                    blocks="24",
                    model_key=model_key,
                )
                self.assertNotEqual(new_stamp_tag, old_stamp_tag)
                self.assertNotEqual(new_cache_path, old_cache_path)

                release_holder.set()
                holder.join(timeout=5.0)
                caller.join(timeout=5.0)
        finally:
            release_holder.set()
            holder.join(timeout=5.0)

        self.assertEqual(err_holder, [])
        self.assertEqual(len(seen_training), 1)
        trained = seen_training[0]
        # Must train on take B's tensor (2.0), never take A (1.0), and outside the sequence lock.
        self.assertTrue(torch.allclose(trained["x_root"], torch.full_like(trained["x_root"], 2.0)))
        self.assertEqual(trained["metadata"]["stamp_tag"], new_stamp_tag)
        self.assertEqual(trained["metadata"]["source_stamp"], list(stamp_b))
        self.assertEqual(trained["metadata"]["root_created"], "2026-12-30T12:00:02")
        self.assertEqual((trained["readers"], trained["writer"]), (0, None))

        adapter, saved_path, was_cached = result_holder["out"]
        self.assertFalse(was_cached)
        self.assertEqual(saved_path, new_cache_path)
        self.assertTrue(os.path.isfile(new_cache_path))
        self.assertFalse(os.path.exists(old_cache_path))
        self.assertEqual(adapter.rank, 4)
        self.assertEqual(
            acquired_keys,
            [
                scene_lora._normalize_anchor_lock_key(old_cache_path),
                scene_lora._normalize_anchor_lock_key(new_cache_path),
            ],
        )
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_take_switch_while_waiting_on_anchor_lock_reuses_existing_new_key_cache(self):
        seq_dir = os.path.join(self.tmpdir, "seq_take_switch_cache_hit")
        entry_a, seg = _write_root_segment(
            seq_dir,
            box_id="b1",
            seed=101,
            fill_value=1.0,
            created="2026-12-30T12:00:01",
        )
        # Exercise dynamic manifest re-resolution (legacy H3C_Continue path); prepared Timeline
        # segments with scene_lora_source fail closed on unarchived take replacement.
        seg.scene_lora_source = None
        model = _make_dummy_model()
        model_key = scene_lora.base_model_identity_key(model, blocks="24")
        stamp_a = store.latent_stamp(seq_dir, entry_a)
        old_cache_path, _ = scene_lora.scene_anchor_path(
            seq_dir,
            "b1",
            stamp_a,
            rank=4,
            steps=2,
            blocks="24",
            model_key=model_key,
        )

        holder_acquired = threading.Event()
        release_holder = threading.Event()
        caller_waiting_on_old_lock = threading.Event()

        def hold_old_anchor_lock():
            with scene_lora._anchor_lock(old_cache_path):
                holder_acquired.set()
                self.assertTrue(release_holder.wait(timeout=5.0))

        orig_anchor_lock = scene_lora._anchor_lock

        def wrapped_anchor_lock(path):
            if scene_lora._normalize_anchor_lock_key(path) == scene_lora._normalize_anchor_lock_key(old_cache_path):
                caller_waiting_on_old_lock.set()
            return orig_anchor_lock(path)

        result_holder: dict = {}
        err_holder: list[BaseException] = []

        def run_caller():
            try:
                result_holder["out"] = scene_lora.get_or_adapt_scene_lora(
                    model, seg, rank=4, steps=2, blocks="24"
                )
            except BaseException as exc:
                err_holder.append(exc)

        holder = threading.Thread(target=hold_old_anchor_lock)
        holder.start()
        self.assertTrue(holder_acquired.wait(timeout=3.0))

        try:
            with (
                mock.patch.object(scene_lora, "_anchor_lock", side_effect=wrapped_anchor_lock),
                mock.patch.object(scene_lora, "adapt_scene_lora") as adapt_mock,
            ):
                caller = threading.Thread(target=run_caller)
                caller.start()
                self.assertTrue(caller_waiting_on_old_lock.wait(timeout=3.0))

                norm_old = scene_lora._normalize_anchor_lock_key(old_cache_path)
                wait_ev = threading.Event()
                for _ in range(200):
                    with scene_lora._ANCHOR_LOCKS_GUARD:
                        entry = scene_lora._ANCHOR_LOCKS.get(norm_old)
                        if entry is not None and entry.refs >= 2:
                            break
                    wait_ev.wait(0.005)
                else:
                    self.fail("Caller never registered as waiter on old anchor lock")

                with nodes.sequence_lock(seq_dir):
                    entry_b, _ = _write_root_segment(
                        seq_dir,
                        box_id="b1",
                        seed=202,
                        fill_value=2.0,
                        created="2026-12-30T12:00:02",
                        mtime_ns=stamp_a[0] + 1_000_000_000,
                    )
                    stamp_b = store.latent_stamp(seq_dir, entry_b)

                new_cache_path, new_stamp_tag = scene_lora.scene_anchor_path(
                    seq_dir,
                    "b1",
                    stamp_b,
                    rank=4,
                    steps=2,
                    blocks="24",
                    model_key=model_key,
                )
                prebaked = _make_dummy_adapter(
                    rank=4,
                    value=0.875,
                    metadata={
                        "stamp_tag": new_stamp_tag,
                        "source_stamp": list(stamp_b),
                        "model_identity": model_key,
                    },
                )
                scene_lora.save_scene_lora(prebaked, new_cache_path)

                release_holder.set()
                holder.join(timeout=5.0)
                caller.join(timeout=5.0)
        finally:
            release_holder.set()
            holder.join(timeout=5.0)

        self.assertEqual(err_holder, [])
        adapt_mock.assert_not_called()
        adapter, saved_path, was_cached = result_holder["out"]
        self.assertTrue(was_cached)
        self.assertEqual(saved_path, new_cache_path)
        self.assertFalse(os.path.exists(old_cache_path))
        down, _ = adapter.layers["blocks.24.attn.out_proj"]
        self.assertTrue(torch.allclose(down, torch.full_like(down, 0.875)))
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_two_keys_same_root_concurrent_training_and_synchronized_pruning_no_race(self):
        seq_dir = os.path.join(self.tmpdir, "seq_two_keys_prune")
        _, seg = _write_root_segment(seq_dir, box_id="b1")
        model = _make_dummy_model()

        anchors_dir = os.path.join(seq_dir, scene_lora.ANCHORS_DIR)
        os.makedirs(anchors_dir, exist_ok=True)
        base_ns = 1_700_000_000_000_000_000
        for i in range(scene_lora.MAX_ANCHOR_FILES_PER_ROOT):
            old_path = os.path.join(anchors_dir, f"scene_b1_a{i:011x}_r2.safetensors")
            scene_lora.save_scene_lora(_make_dummy_adapter(rank=2, value=0.1 * (i + 1)), old_path)
            ts = base_ns + i * 1_000_000_000
            os.utime(old_path, ns=(ts, ts))

        both_in_training = threading.Barrier(2, timeout=3.0)
        root_locks_during_training: list[int] = []
        state_lock = threading.Lock()
        active_pruners = 0
        max_concurrent_pruners = 0
        orig_prune = scene_lora._prune_old_anchors

        def fake_adapt(*args, **kwargs):
            with scene_lora._ANCHOR_ROOT_LOCKS_GUARD:
                held = len(scene_lora._ANCHOR_ROOT_LOCKS)
            with state_lock:
                root_locks_during_training.append(held)
            both_in_training.wait()
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), metadata=kwargs.get("metadata"))

        def wrapped_prune(a_dir: str, safe_id: str, keep_path: str) -> None:
            nonlocal active_pruners, max_concurrent_pruners
            with state_lock:
                active_pruners += 1
                max_concurrent_pruners = max(max_concurrent_pruners, active_pruners)
            try:
                threading.Event().wait(0.02)
                orig_prune(a_dir, safe_id, keep_path)
            finally:
                with state_lock:
                    active_pruners -= 1

        results: dict[int, tuple] = {}
        errors: list[BaseException] = []

        def run_rank(r: int):
            try:
                results[r] = scene_lora.get_or_adapt_scene_lora(model, seg, rank=r, steps=2, blocks="24")
            except BaseException as exc:
                errors.append(exc)

        with (
            mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt),
            mock.patch.object(scene_lora, "_prune_old_anchors", side_effect=wrapped_prune),
        ):
            t1 = threading.Thread(target=run_rank, args=(4,))
            t2 = threading.Thread(target=run_rank, args=(6,))
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(sorted(results.keys()), [4, 6])
        self.assertEqual(root_locks_during_training, [0, 0])
        self.assertEqual(max_concurrent_pruners, 1)
        self.assertTrue(os.path.isfile(results[4][1]))
        self.assertTrue(os.path.isfile(results[6][1]))
        remaining = [f for f in os.listdir(anchors_dir) if f.startswith("scene_b1_") and f.endswith(".safetensors")]
        self.assertEqual(len(remaining), scene_lora.MAX_ANCHOR_FILES_PER_ROOT)
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})
        with scene_lora._ANCHOR_ROOT_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_ROOT_LOCKS, {})

    def test_cache_hit_and_sibling_pruning_coordinated_without_file_not_found(self):
        seq_dir = os.path.join(self.tmpdir, "seq_cache_hit_vs_prune")
        entry, seg = _write_root_segment(seq_dir, box_id="b1")
        stamp = store.latent_stamp(seq_dir, entry)
        model = _make_dummy_model()
        model_key = scene_lora.base_model_identity_key(model, blocks="24")

        cache_path_r4, _ = scene_lora.scene_anchor_path(
            seq_dir, "b1", stamp, rank=4, steps=2, blocks="24", model_key=model_key
        )
        anchors_dir = os.path.dirname(cache_path_r4)
        os.makedirs(anchors_dir, exist_ok=True)

        # Make rank=4 the oldest anchor file among MAX_ANCHOR_FILES_PER_ROOT so sibling pruning deletes it.
        base_ns = 1_700_000_000_000_000_000
        scene_lora.save_scene_lora(
            _make_dummy_adapter(rank=4, value=0.25, metadata={"model_identity": model_key}),
            cache_path_r4,
        )
        os.utime(cache_path_r4, ns=(base_ns, base_ns))
        for i in range(1, scene_lora.MAX_ANCHOR_FILES_PER_ROOT):
            sibling = os.path.join(anchors_dir, f"scene_b1_b{i:011x}_r2.safetensors")
            scene_lora.save_scene_lora(_make_dummy_adapter(rank=2, value=0.1 * i), sibling)
            ts = base_ns + i * 1_000_000_000
            os.utime(sibling, ns=(ts, ts))

        prune_entered = threading.Event()
        allow_prune = threading.Event()
        orig_prune = scene_lora._prune_old_anchors
        prune_calls: list[str] = []

        def synchronized_prune(a_dir: str, safe_id: str, keep_path: str) -> None:
            prune_calls.append(keep_path)
            if len(prune_calls) == 1:
                prune_entered.set()
                self.assertTrue(allow_prune.wait(timeout=5.0), "Timed out waiting for reader on root lock")
            orig_prune(a_dir, safe_id, keep_path)

        adapted_ranks: list[int] = []
        adapt_lock = threading.Lock()

        def fake_adapt(*args, **kwargs):
            r = int(kwargs.get("rank", 4))
            with adapt_lock:
                adapted_ranks.append(r)
            return _make_dummy_adapter(rank=r, value=0.5 if r == 4 else 0.75, metadata=kwargs.get("metadata"))

        results: dict[int, tuple] = {}
        errors: list[BaseException] = []

        def run_rank(r: int):
            try:
                results[r] = scene_lora.get_or_adapt_scene_lora(model, seg, rank=r, steps=2, blocks="24")
            except BaseException as exc:
                errors.append(exc)

        root_key = scene_lora._normalize_anchor_root_lock_key(anchors_dir, "b1")
        with (
            mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt),
            mock.patch.object(scene_lora, "_prune_old_anchors", side_effect=synchronized_prune),
        ):
            t_pruner = threading.Thread(target=run_rank, args=(6,))
            t_pruner.start()
            self.assertTrue(prune_entered.wait(timeout=3.0), "Pruner never entered _prune_old_anchors")

            # Start rank=4 reader while rank=6 holds the per-root cache lock and is about to prune rank=4's file.
            t_reader = threading.Thread(target=run_rank, args=(4,))
            t_reader.start()

            wait_ev = threading.Event()
            for _ in range(200):
                with scene_lora._ANCHOR_ROOT_LOCKS_GUARD:
                    lock_entry = scene_lora._ANCHOR_ROOT_LOCKS.get(root_key)
                    if lock_entry is not None and lock_entry.refs >= 2:
                        break
                wait_ev.wait(0.005)
            else:
                allow_prune.set()
                self.fail("Reader never queued on _anchor_root_lock while sibling was pruning")

            allow_prune.set()
            t_pruner.join(timeout=5.0)
            t_reader.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(sorted(results.keys()), [4, 6])
        self.assertEqual(sorted(adapted_ranks), [4, 6])
        adapter_r4, path_r4, was_cached_r4 = results[4]
        self.assertFalse(was_cached_r4)
        self.assertEqual(path_r4, cache_path_r4)
        self.assertTrue(os.path.isfile(cache_path_r4))
        down, _ = adapter_r4.layers["blocks.24.attn.out_proj"]
        self.assertTrue(torch.allclose(down, torch.full_like(down, 0.5)))
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})
        with scene_lora._ANCHOR_ROOT_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_ROOT_LOCKS, {})

    def test_prune_old_anchors_tolerates_externally_vanished_file(self):
        anchors_dir = os.path.join(self.tmpdir, "anchors_vanished")
        os.makedirs(anchors_dir, exist_ok=True)
        keep_path = os.path.join(anchors_dir, "scene_b1_ffffffffffff_r4.safetensors")
        paths = [keep_path] + [
            os.path.join(anchors_dir, f"scene_b1_c{i:011x}_r4.safetensors")
            for i in range(scene_lora.MAX_ANCHOR_FILES_PER_ROOT + 1)
        ]
        base_ns = 1_700_000_000_000_000_000
        for idx, p in enumerate(paths):
            with open(p, "wb") as fh:
                fh.write(b"stub")
            ts = base_ns + idx * 1_000_000_000
            os.utime(p, ns=(ts, ts))

        vanish_target = os.path.normcase(os.path.abspath(paths[1]))
        orig_getmtime = os.path.getmtime
        vanished_once = False

        def racing_getmtime(path):
            nonlocal vanished_once
            if not vanished_once and os.path.normcase(os.path.abspath(path)) == vanish_target:
                vanished_once = True
                os.remove(path)
            return orig_getmtime(path)

        with mock.patch("os.path.getmtime", side_effect=racing_getmtime):
            scene_lora._prune_old_anchors(anchors_dir, "b1", keep_path)

        self.assertTrue(vanished_once)
        self.assertTrue(os.path.isfile(keep_path))
        remaining = [
            f
            for f in os.listdir(anchors_dir)
            if (parsed := scene_lora._parse_anchor_filename(f)) is not None and parsed[0] == "b1"
        ]
        self.assertLessEqual(len(remaining), scene_lora.MAX_ANCHOR_FILES_PER_ROOT)

    def test_prune_old_anchors_matches_exact_root_stamp_rank_not_prefix(self):
        self.assertEqual(
            scene_lora._parse_anchor_filename("scene_scene-a_0123456789ab_r4.safetensors"),
            ("scene-a", "0123456789ab", 4),
        )
        self.assertEqual(
            scene_lora._parse_anchor_filename("scene_scene-a_b_0123456789ab_r16.safetensors"),
            ("scene-a_b", "0123456789ab", 16),
        )
        self.assertEqual(
            scene_lora._parse_anchor_filename("scene_scene-a_0123456789ab_r4_fedcba987654_r8.safetensors"),
            ("scene-a_0123456789ab_r4", "fedcba987654", 8),
        )
        for bad_name in (
            "scene_scene-a_nothex000000_r4.safetensors",
            "scene_scene-a_0123456789a_r4.safetensors",
            "scene_scene-a_0123456789ab_4.safetensors",
            "scene_scene-a_0123456789ab_r4.safetensors.tmp.123",
            "scene_scene-a_custom.safetensors",
            "other_scene-a_0123456789ab_r4.safetensors",
        ):
            self.assertIsNone(scene_lora._parse_anchor_filename(bad_name), f"Should reject {bad_name}")

        anchors_dir = os.path.join(self.tmpdir, "anchors_prefix_ids")
        os.makedirs(anchors_dir, exist_ok=True)
        base_ns = 1_700_000_000_000_000_000

        # Give unrelated prefix-matching roots (`scene-a_b`, `scene-a_b_c`) and custom files
        # older timestamps than `scene-a` so a prefix-based pruner would evict them first.
        unrelated_paths = [
            os.path.join(anchors_dir, f"scene_scene-a_b_d{i:011x}_r4.safetensors") for i in range(3)
        ] + [
            os.path.join(anchors_dir, "scene_scene-a_b_c_e00000000001_r6.safetensors"),
            os.path.join(anchors_dir, "scene_scene-a_custom.safetensors"),
        ]
        for idx, p in enumerate(unrelated_paths):
            with open(p, "wb") as fh:
                fh.write(b"unrelated")
            ts = base_ns + idx * 1_000_000_000
            os.utime(p, ns=(ts, ts))

        scene_a_paths = [
            os.path.join(anchors_dir, f"scene_scene-a_a{i:011x}_r4.safetensors")
            for i in range(scene_lora.MAX_ANCHOR_FILES_PER_ROOT + 2)
        ]
        for idx, p in enumerate(scene_a_paths):
            with open(p, "wb") as fh:
                fh.write(b"scene-a")
            ts = base_ns + (100 + idx) * 1_000_000_000
            os.utime(p, ns=(ts, ts))

        keep_a = scene_a_paths[-1]
        scene_lora._prune_old_anchors(anchors_dir, "scene-a", keep_a)

        # Every unrelated / prefix-related root file must remain untouched.
        for p in unrelated_paths:
            self.assertTrue(os.path.isfile(p), f"Prefix-related or unrelated file was evicted: {p}")

        # Exactly the two oldest `scene-a` files are evicted; the newest MAX_ANCHOR_FILES_PER_ROOT remain.
        self.assertFalse(os.path.exists(scene_a_paths[0]))
        self.assertFalse(os.path.exists(scene_a_paths[1]))
        for p in scene_a_paths[2:]:
            self.assertTrue(os.path.isfile(p), f"Recent scene-a file was unexpectedly evicted: {p}")

    def test_prefix_related_roots_prune_and_save_concurrently_without_cross_eviction(self):
        seq_dir = os.path.join(self.tmpdir, "seq_prefix_roots_concurrent")
        _, seg_a = _write_root_segment(
            seq_dir,
            box_id="scene-a",
            seed=101,
            fill_value=1.0,
            created="2026-12-30T12:00:01",
            index=1,
            append=False,
        )
        _, seg_ab = _write_root_segment(
            seq_dir,
            box_id="scene-a_b",
            seed=202,
            fill_value=2.0,
            created="2026-12-30T12:00:02",
            index=2,
            append=True,
        )
        model = _make_dummy_model()

        anchors_dir = os.path.join(seq_dir, scene_lora.ANCHORS_DIR)
        os.makedirs(anchors_dir, exist_ok=True)
        base_ns = 1_700_000_000_000_000_000

        # Pre-populate `scene-a_b` with older files than `scene-a` so prefix matching would evict them.
        old_ab_paths = []
        for i in range(2):
            p = os.path.join(anchors_dir, f"scene_scene-a_b_b{i:011x}_r2.safetensors")
            scene_lora.save_scene_lora(_make_dummy_adapter(rank=2, value=0.2 + 0.1 * i), p)
            ts = base_ns + i * 1_000_000_000
            os.utime(p, ns=(ts, ts))
            old_ab_paths.append(p)

        old_a_paths = []
        for i in range(scene_lora.MAX_ANCHOR_FILES_PER_ROOT):
            p = os.path.join(anchors_dir, f"scene_scene-a_a{i:011x}_r2.safetensors")
            scene_lora.save_scene_lora(_make_dummy_adapter(rank=2, value=0.5 + 0.1 * i), p)
            ts = base_ns + (50 + i) * 1_000_000_000
            os.utime(p, ns=(ts, ts))
            old_a_paths.append(p)

        # Synchronize `scene-a` pruning with `scene-a_b` post-save/pre-warm-load to prove
        # their distinct per-root locks run concurrently without cross-root eviction or races.
        prune_vs_save_barrier = threading.Barrier(2, timeout=3.0)
        orig_prune = scene_lora._prune_old_anchors
        orig_save = scene_lora.save_scene_lora

        def wrapped_prune(a_dir: str, safe_id: str, keep_path: str) -> None:
            if safe_id == "scene-a":
                prune_vs_save_barrier.wait()
            orig_prune(a_dir, safe_id, keep_path)

        def wrapped_save(adapter, path) -> str:
            out = orig_save(adapter, path)
            parsed = scene_lora._parse_anchor_filename(os.path.basename(out))
            if parsed is not None and parsed[0] == "scene-a_b":
                prune_vs_save_barrier.wait()
            return out

        def fake_adapt(*args, **kwargs):
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), metadata=kwargs.get("metadata"))

        results: dict[str, tuple] = {}
        errors: list[BaseException] = []

        def run_root(name: str, seg):
            try:
                results[name] = scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")
            except BaseException as exc:
                errors.append(exc)

        with (
            mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt),
            mock.patch.object(scene_lora, "_prune_old_anchors", side_effect=wrapped_prune),
            mock.patch.object(scene_lora, "save_scene_lora", side_effect=wrapped_save),
        ):
            t_a = threading.Thread(target=run_root, args=("scene-a", seg_a))
            t_ab = threading.Thread(target=run_root, args=("scene-a_b", seg_ab))
            t_a.start()
            t_ab.start()
            t_a.join(timeout=5.0)
            t_ab.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(sorted(results.keys()), ["scene-a", "scene-a_b"])
        path_a = results["scene-a"][1]
        path_ab = results["scene-a_b"][1]
        self.assertTrue(os.path.isfile(path_a))
        self.assertTrue(os.path.isfile(path_ab))

        # `scene-a` evicted only its own oldest file; `scene-a_b` kept all its existing + new files.
        self.assertFalse(os.path.exists(old_a_paths[0]))
        for p in old_a_paths[1:]:
            self.assertTrue(os.path.isfile(p))
        for p in old_ab_paths:
            self.assertTrue(os.path.isfile(p), f"scene-a_b file was evicted by scene-a prune: {p}")

        remaining_a = [
            f
            for f in os.listdir(anchors_dir)
            if (parsed := scene_lora._parse_anchor_filename(f)) is not None and parsed[0] == "scene-a"
        ]
        remaining_ab = [
            f
            for f in os.listdir(anchors_dir)
            if (parsed := scene_lora._parse_anchor_filename(f)) is not None and parsed[0] == "scene-a_b"
        ]
        self.assertEqual(len(remaining_a), scene_lora.MAX_ANCHOR_FILES_PER_ROOT)
        self.assertEqual(len(remaining_ab), 3)
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})
        with scene_lora._ANCHOR_ROOT_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_ROOT_LOCKS, {})

    def test_load_models_gpu_interrupt_and_oom_propagate_call_soft_empty_cache_and_write_no_cache(self):
        class _InterruptProcessingException(Exception):
            pass

        for label, exc_factory in (
            ("interrupt", lambda: _InterruptProcessingException("user cancelled")),
            ("oom", lambda: torch.cuda.OutOfMemoryError("simulated CUDA OOM")),
        ):
            with self.subTest(case=label):
                seq_dir = os.path.join(self.tmpdir, f"seq_load_fail_{label}")
                _, seg = _write_root_segment(seq_dir)
                cuda_dev = types.SimpleNamespace(type="cuda")
                model = _make_dummy_model(load_device=cuda_dev)

                soft_empty_calls = 0

                def fake_load_models_gpu(models, **kwargs):
                    raise exc_factory()

                def fake_soft_empty_cache():
                    nonlocal soft_empty_calls
                    soft_empty_calls += 1

                fake_cmm = types.ModuleType("comfy.model_management")
                fake_cmm.load_models_gpu = fake_load_models_gpu
                fake_cmm.soft_empty_cache = fake_soft_empty_cache
                fake_comfy = types.ModuleType("comfy")
                fake_comfy.model_management = fake_cmm

                expected_exc = type(exc_factory())
                with (
                    mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_management": fake_cmm}),
                    mock.patch.object(scene_lora, "adapt_scene_lora") as mock_adapt,
                ):
                    with self.assertRaises(expected_exc):
                        scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")

                mock_adapt.assert_not_called()
                self.assertEqual(soft_empty_calls, 1)
                anchors_dir = os.path.join(seq_dir, scene_lora.ANCHORS_DIR)
                self.assertFalse(os.path.exists(anchors_dir))
                with scene_lora._ANCHOR_LOCKS_GUARD:
                    self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_partial_comfy_model_management_stub_without_load_or_interrupt_succeeds(self):
        seq_dir = os.path.join(self.tmpdir, "seq_partial_cmm")
        _, seg = _write_root_segment(seq_dir)
        cuda_dev = types.SimpleNamespace(type="cuda")
        model = _make_dummy_model(load_device=cuda_dev)

        soft_empty_calls = 0

        def fake_soft_empty_cache():
            nonlocal soft_empty_calls
            soft_empty_calls += 1

        fake_cmm = types.ModuleType("comfy.model_management")
        fake_cmm.soft_empty_cache = fake_soft_empty_cache
        fake_comfy = types.ModuleType("comfy")
        fake_comfy.model_management = fake_cmm

        def fake_adapt(*args, **kwargs):
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), metadata=kwargs.get("metadata"))

        with (
            mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_management": fake_cmm}),
            mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt),
        ):
            adapter, cache_path, was_cached = scene_lora.get_or_adapt_scene_lora(
                model, seg, rank=4, steps=2, blocks="24"
            )

        self.assertFalse(was_cached)
        self.assertTrue(os.path.isfile(cache_path))
        self.assertEqual(adapter.rank, 4)
        self.assertEqual(soft_empty_calls, 1)

    def test_interrupt_before_gpu_load_aborts_before_load_models_gpu_and_adapt(self):
        class _InterruptProcessingException(Exception):
            pass

        seq_dir = os.path.join(self.tmpdir, "seq_pre_load_interrupt")
        _, seg = _write_root_segment(seq_dir)
        cuda_dev = types.SimpleNamespace(type="cuda")
        model = _make_dummy_model(load_device=cuda_dev)

        load_calls = 0

        def fake_load_models_gpu(models, **kwargs):
            nonlocal load_calls
            load_calls += 1

        def fake_throw_if_interrupted():
            raise _InterruptProcessingException("interrupted before load")

        fake_cmm = types.ModuleType("comfy.model_management")
        fake_cmm.load_models_gpu = fake_load_models_gpu
        fake_cmm.soft_empty_cache = lambda: None
        fake_cmm.throw_exception_if_processing_interrupted = fake_throw_if_interrupted
        fake_comfy = types.ModuleType("comfy")
        fake_comfy.model_management = fake_cmm

        with (
            mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_management": fake_cmm}),
            mock.patch.object(scene_lora, "adapt_scene_lora") as mock_adapt,
        ):
            with self.assertRaises(_InterruptProcessingException):
                scene_lora.get_or_adapt_scene_lora(model, seg, rank=4, steps=2, blocks="24")

        self.assertEqual(load_calls, 0)
        mock_adapt.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(seq_dir, scene_lora.ANCHORS_DIR)))
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})

    def test_interrupt_stops_adapt_scene_lora_and_feature_ttt_early_and_cleans_up_hooks_and_grads(self):
        class _InterruptProcessingException(Exception):
            pass

        class _RunnableTinyDiT(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.latents_dim = 24
                self.patch_size = (1, 2, 2)
                attn = torch.nn.Module()
                attn.qkv_proj = torch.nn.Linear(24, 24, bias=False)
                attn.out_proj = torch.nn.Linear(24, 24, bias=False)
                block = torch.nn.Module()
                block.attn = attn
                self.blocks = torch.nn.ModuleList(
                    [block if i == 24 else torch.nn.Module() for i in range(25)]
                )
                self.forward_calls = 0

            def forward(self, x, ts, ctx, transformer_options=None):
                self.forward_calls += 1
                b, c, t, h, w = x.shape
                flat = x.permute(0, 2, 3, 4, 1).reshape(-1, c)
                attn = self.blocks[24].attn
                out = attn.out_proj(attn.qkv_proj(flat))
                return out.reshape(b, t, h, w, c).permute(0, 4, 1, 2, 3)

        x_root = torch.randn((1, 24, 3, 4, 4), generator=torch.Generator("cpu").manual_seed(17))

        # 1. Autograd path (`adapt_scene_lora`): interrupt after 1 forward pass, verify hooks removed & requires_grad restored.
        dm_autograd = _RunnableTinyDiT()
        orig_grad_flags = [p.requires_grad for p in dm_autograd.parameters()]
        self.assertTrue(all(orig_grad_flags))

        def interrupt_after_first_autograd_forward():
            if dm_autograd.forward_calls >= 1:
                raise _InterruptProcessingException("stop autograd TTT")

        fake_cmm = types.ModuleType("comfy.model_management")
        fake_cmm.throw_exception_if_processing_interrupted = interrupt_after_first_autograd_forward
        fake_comfy = types.ModuleType("comfy")
        fake_comfy.model_management = fake_cmm

        with mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_management": fake_cmm}):
            with self.assertRaises(_InterruptProcessingException):
                scene_lora.adapt_scene_lora(
                    dm_autograd,
                    x_root,
                    rank=2,
                    steps=4,
                    blocks="24",
                    targets="attn",
                    num_strata=2,
                    max_tokens=2,
                    spatial_crop=4,
                    seed=17,
                )

        # Stopped after the first stratum forward pass instead of running all 4 steps * 2 strata (+ evals).
        self.assertEqual(dm_autograd.forward_calls, 1)
        self.assertEqual(len(dm_autograd.blocks[24].attn.qkv_proj._forward_hooks), 0)
        self.assertEqual(len(dm_autograd.blocks[24].attn.out_proj._forward_hooks), 0)
        self.assertEqual([p.requires_grad for p in dm_autograd.parameters()], orig_grad_flags)

        # 2. Feature-TTT path (`_adapt_scene_lora_feature_ttt`): interrupt between clean and noisy probe passes.
        dm_feat = _RunnableTinyDiT()
        resolved = scene_lora.resolve_target_modules(dm_feat, "24", "attn")
        probes = scene_lora._build_stratified_probes(
            x_root,
            patch_size=(1, 2, 2),
            sigma_range=(0.25, 0.75),
            num_strata=2,
            max_tokens=2,
            spatial_crop=4,
            seed=17,
            device=torch.device("cpu"),
        )
        ctx = scene_lora._build_default_context(dm_feat, torch.device("cpu"), torch.float32)

        def interrupt_after_clean_probe():
            if dm_feat.forward_calls >= 1:
                raise _InterruptProcessingException("stop feature TTT")

        fake_cmm.throw_exception_if_processing_interrupted = interrupt_after_clean_probe
        with mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_management": fake_cmm}):
            with self.assertRaises(_InterruptProcessingException):
                scene_lora._adapt_scene_lora_feature_ttt(
                    dm_feat,
                    resolved,
                    probes,
                    rank=2,
                    eff_alpha=2.0,
                    steps=4,
                    lr=2e-3,
                    weight_decay=1e-3,
                    seed=17,
                    device=torch.device("cpu"),
                    ctx_tensor=ctx,
                    ttt_topts={},
                )

        # Stopped right after the first clean probe pass (before noisy probe or second stratum).
        self.assertEqual(dm_feat.forward_calls, 1)
        self.assertEqual(len(dm_feat.blocks[24].attn.qkv_proj._forward_hooks), 0)
        self.assertEqual(len(dm_feat.blocks[24].attn.out_proj._forward_hooks), 0)

    def test_prepared_segment_concurrent_archival_resolves_archived_take_while_unarchived_overwrite_fails_closed(self):
        # 1. Concurrent archival: take A is archived into takes/ and replaced by take B while caller waits on lock.
        #    Prepared Timeline segment (scene_lora_source set) must follow take A into takes/ and train on take A (1.0).
        seq_arch = os.path.join(self.tmpdir, "seq_prepared_concurrent_archive")
        entry_a, seg_a = _write_root_segment(
            seq_arch,
            box_id="b1",
            seed=101,
            fill_value=1.0,
            created="2026-12-30T12:00:01",
        )
        self.assertIsNotNone(seg_a.scene_lora_source)
        model = _make_dummy_model()
        model_key = scene_lora.base_model_identity_key(model, blocks="24")
        stamp_a = store.latent_stamp(seq_arch, entry_a)
        lock_path_a, _ = scene_lora.scene_anchor_path(
            seq_arch, "b1", stamp_a, rank=4, steps=2, blocks="24", model_key=model_key
        )

        holder_acquired = threading.Event()
        release_holder = threading.Event()
        caller_waiting = threading.Event()

        def hold_lock():
            with scene_lora._anchor_lock(lock_path_a):
                holder_acquired.set()
                self.assertTrue(release_holder.wait(timeout=5.0))

        orig_anchor_lock = scene_lora._anchor_lock

        def wrapped_lock(path):
            if scene_lora._normalize_anchor_lock_key(path) == scene_lora._normalize_anchor_lock_key(lock_path_a):
                caller_waiting.set()
            return orig_anchor_lock(path)

        seen_x_roots: list[torch.Tensor] = []

        def fake_adapt(diffusion_model, x_root, **kwargs):
            seen_x_roots.append(x_root.detach().clone())
            return _make_dummy_adapter(rank=kwargs.get("rank", 4), value=0.5, metadata=kwargs.get("metadata"))

        res_arch: dict = {}
        err_arch: list[BaseException] = []

        def run_arch():
            try:
                res_arch["out"] = scene_lora.get_or_adapt_scene_lora(model, seg_a, rank=4, steps=2, blocks="24")
            except BaseException as exc:
                err_arch.append(exc)

        holder = threading.Thread(target=hold_lock)
        holder.start()
        self.assertTrue(holder_acquired.wait(timeout=3.0))
        try:
            with (
                mock.patch.object(scene_lora, "_anchor_lock", side_effect=wrapped_lock),
                mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=fake_adapt),
            ):
                caller = threading.Thread(target=run_arch)
                caller.start()
                self.assertTrue(caller_waiting.wait(timeout=3.0))

                norm_a = scene_lora._normalize_anchor_lock_key(lock_path_a)
                wait_ev = threading.Event()
                for _ in range(200):
                    with scene_lora._ANCHOR_LOCKS_GUARD:
                        entry = scene_lora._ANCHOR_LOCKS.get(norm_a)
                        if entry is not None and entry.refs >= 2:
                            break
                    wait_ev.wait(0.005)
                else:
                    self.fail("Caller never waited on lock_path_a")

                # Archive take A under takes/ and overwrite active seg_0001 with take B (fill_value=2.0).
                with nodes.sequence_lock(seq_arch):
                    arch_rel = "takes/2026-12-30_12-00-01"
                    arch_dir = os.path.join(seq_arch, arch_rel)
                    os.makedirs(arch_dir, exist_ok=True)
                    shutil.copy2(store._latent_path(seq_arch, entry_a), store._latent_path(arch_dir, entry_a))
                    _write_root_segment(
                        seq_arch,
                        box_id="b1",
                        seed=202,
                        fill_value=2.0,
                        created="2026-12-30T12:00:02",
                        mtime_ns=stamp_a[0] + 1_000_000_000,
                    )

                release_holder.set()
                holder.join(timeout=5.0)
                caller.join(timeout=5.0)
        finally:
            release_holder.set()
            holder.join(timeout=5.0)

        self.assertEqual(err_arch, [])
        self.assertEqual(len(seen_x_roots), 1)
        self.assertTrue(torch.allclose(seen_x_roots[0], torch.full_like(seen_x_roots[0], 1.0)))
        _, saved_path, was_cached = res_arch["out"]
        self.assertFalse(was_cached)
        self.assertTrue(os.path.isfile(saved_path))

        # 2. Concurrent unarchived overwrite: take A is replaced in place without archiving.
        #    Prepared Timeline segment must fail closed with ValueError and never call adapt_scene_lora.
        seq_over = os.path.join(self.tmpdir, "seq_prepared_concurrent_overwrite")
        entry_o1, seg_o1 = _write_root_segment(
            seq_over,
            box_id="b1",
            seed=101,
            fill_value=1.0,
            created="2026-12-30T12:00:01",
        )
        stamp_o1 = store.latent_stamp(seq_over, entry_o1)
        lock_path_o1, _ = scene_lora.scene_anchor_path(
            seq_over, "b1", stamp_o1, rank=4, steps=2, blocks="24", model_key=model_key
        )

        holder_acquired2 = threading.Event()
        release_holder2 = threading.Event()
        caller_waiting2 = threading.Event()

        def hold_lock2():
            with scene_lora._anchor_lock(lock_path_o1):
                holder_acquired2.set()
                self.assertTrue(release_holder2.wait(timeout=5.0))

        def wrapped_lock2(path):
            if scene_lora._normalize_anchor_lock_key(path) == scene_lora._normalize_anchor_lock_key(lock_path_o1):
                caller_waiting2.set()
            return orig_anchor_lock(path)

        err_over: list[BaseException] = []

        def run_over():
            try:
                scene_lora.get_or_adapt_scene_lora(model, seg_o1, rank=4, steps=2, blocks="24")
            except BaseException as exc:
                err_over.append(exc)

        holder2 = threading.Thread(target=hold_lock2)
        holder2.start()
        self.assertTrue(holder_acquired2.wait(timeout=3.0))
        try:
            with (
                mock.patch.object(scene_lora, "_anchor_lock", side_effect=wrapped_lock2),
                mock.patch.object(scene_lora, "adapt_scene_lora") as spy_adapt,
            ):
                caller2 = threading.Thread(target=run_over)
                caller2.start()
                self.assertTrue(caller_waiting2.wait(timeout=3.0))

                norm_o1 = scene_lora._normalize_anchor_lock_key(lock_path_o1)
                wait_ev2 = threading.Event()
                for _ in range(200):
                    with scene_lora._ANCHOR_LOCKS_GUARD:
                        entry = scene_lora._ANCHOR_LOCKS.get(norm_o1)
                        if entry is not None and entry.refs >= 2:
                            break
                    wait_ev2.wait(0.005)
                else:
                    self.fail("Caller never waited on lock_path_o1")

                with nodes.sequence_lock(seq_over):
                    _write_root_segment(
                        seq_over,
                        box_id="b1",
                        seed=202,
                        fill_value=2.0,
                        created="2026-12-30T12:00:02",
                        mtime_ns=stamp_o1[0] + 1_000_000_000,
                    )

                release_holder2.set()
                holder2.join(timeout=5.0)
                caller2.join(timeout=5.0)
                spy_adapt.assert_not_called()
        finally:
            release_holder2.set()
            holder2.join(timeout=5.0)

        self.assertEqual(len(err_over), 1)
        self.assertIsInstance(err_over[0], ValueError)
        self.assertIn("prepare the Timeline again", str(err_over[0]))
        self.assertFalse(os.path.exists(os.path.join(seq_over, scene_lora.ANCHORS_DIR)))
        with scene_lora._ANCHOR_LOCKS_GUARD:
            self.assertEqual(scene_lora._ANCHOR_LOCKS, {})


if __name__ == "__main__":
    unittest.main()
