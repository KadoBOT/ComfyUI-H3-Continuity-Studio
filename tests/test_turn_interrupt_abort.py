"""Tests for cooperative abort of local LLM HTTP requests on H3C_StoryTurn interruption."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import io
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import aiohttp
from aiohttp import web
from PIL import Image


def _bootstrap_comfy_or_stubs():
    """Use real ComfyUI CPU when COMFY_ROOT is set; otherwise install minimal stubs for missing modules."""
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        return

    if "comfy.model_management" not in sys.modules:
        class InterruptProcessingException(Exception):
            pass

        comfy_pkg = types.ModuleType("comfy")
        comfy_pkg.__path__ = []
        mm = types.ModuleType("comfy.model_management")
        mm.InterruptProcessingException = InterruptProcessingException
        mm.throw_exception_if_processing_interrupted = lambda: None
        mm.unload_all_models = lambda: None
        mm.soft_empty_cache = lambda: None
        mm.current_loaded_models = []
        nt = types.ModuleType("comfy.nested_tensor")
        nt.NestedTensor = type("NestedTensor", (), {"is_nested": True})
        comfy_pkg.model_management = mm
        comfy_pkg.nested_tensor = nt
        sys.modules["comfy"] = comfy_pkg
        sys.modules["comfy.model_management"] = mm
        sys.modules["comfy.nested_tensor"] = nt

    if "comfy_extras.nodes_audio" not in sys.modules:
        try:
            importlib.import_module("comfy_extras.nodes_audio")
        except ImportError:
            ce_pkg = types.ModuleType("comfy_extras")
            ce_pkg.__path__ = []
            na_mod = types.ModuleType("comfy_extras.nodes_audio")
            na_mod.load = lambda *_a, **_kw: None
            ce_pkg.nodes_audio = na_mod
            sys.modules["comfy_extras"] = ce_pkg
            sys.modules["comfy_extras.nodes_audio"] = na_mod

    if "comfy_execution.graph_utils" not in sys.modules:
        try:
            importlib.import_module("comfy_execution.graph_utils")
        except ImportError:
            cex_pkg = types.ModuleType("comfy_execution")
            cex_pkg.__path__ = []
            gu_mod = types.ModuleType("comfy_execution.graph_utils")
            gu_mod.ExecutionBlocker = type("ExecutionBlocker", (), {})
            gu_mod.is_link = lambda v: isinstance(v, list) and len(v) == 2
            cex_pkg.graph_utils = gu_mod
            sys.modules["comfy_execution"] = cex_pkg
            sys.modules["comfy_execution.graph_utils"] = gu_mod

    if "folder_paths" not in sys.modules:
        fp = types.ModuleType("folder_paths")
        tmp_root = tempfile.mkdtemp(prefix="h3c-turn-abort-stub-")
        fp.get_output_directory = lambda: tmp_root
        fp.get_input_directory = lambda: tmp_root
        fp.get_temp_directory = lambda: tmp_root
        fp.get_user_directory = lambda: tmp_root

        def _get_system_user_directory(name="default"):
            target = os.path.join(tmp_root, "__system", str(name))
            os.makedirs(target, exist_ok=True)
            return target

        fp.get_system_user_directory = _get_system_user_directory
        fp.get_filename_list = lambda _kind: []
        sys.modules["folder_paths"] = fp

    if "torch" not in sys.modules:
        try:
            importlib.import_module("torch")
        except ImportError:
            torch_mod = types.ModuleType("torch")
            torch_mod.__path__ = []
            torch_mod.cuda = SimpleNamespace(is_available=lambda: False)
            torch_mod.Tensor = object
            torch_mod.float32 = "float32"
            torch_mod.tensor = lambda v, **_kw: v
            torch_nn = types.ModuleType("torch.nn")
            torch_nn.__path__ = []
            torch_nn_func = types.ModuleType("torch.nn.functional")
            torch_nn.functional = torch_nn_func
            torch_mod.nn = torch_nn
            sys.modules["torch"] = torch_mod
            sys.modules["torch.nn"] = torch_nn
            sys.modules["torch.nn.functional"] = torch_nn_func

    if "numpy" not in sys.modules:
        try:
            importlib.import_module("numpy")
        except ImportError:
            np_mod = types.ModuleType("numpy")
            np_mod.ndarray = object
            np_mod.float32 = float
            np_mod.array = lambda v, **_kw: v
            sys.modules["numpy"] = np_mod

    if "safetensors" not in sys.modules:
        try:
            importlib.import_module("safetensors")
        except ImportError:
            st_mod = types.ModuleType("safetensors")
            st_mod.__path__ = []
            st_mod.safe_open = lambda *_a, **_kw: None
            st_mod.SafetensorError = RuntimeError
            st_torch = types.ModuleType("safetensors.torch")
            st_torch.save_file = lambda *_a, **_kw: None
            st_torch.load_file = lambda *_a, **_kw: {}
            st_mod.torch = st_torch
            sys.modules["safetensors"] = st_mod
            sys.modules["safetensors.torch"] = st_torch

    if "av" not in sys.modules:
        try:
            importlib.import_module("av")
        except ImportError:
            av_mod = types.ModuleType("av")
            av_mod.error = SimpleNamespace(FFmpegError=RuntimeError)
            sys.modules["av"] = av_mod

    if "server" not in sys.modules:
        srv_mod = types.ModuleType("server")
        srv_mod.PromptServer = SimpleNamespace(instance=None)
        sys.modules["server"] = srv_mod

    if "comfy_api.latest" not in sys.modules:
        comfy_api = types.ModuleType("comfy_api")
        comfy_api.__path__ = []
        latest = types.ModuleType("comfy_api.latest")
        latest.__path__ = []
        io_mod = types.ModuleType("comfy_api.latest.io")
        ui_mod = types.ModuleType("comfy_api.latest.ui")
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        input_impl.__path__ = []
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")
        video_types.set_video_color_properties = lambda *_a, **_kw: None
        video_types.video_stream_color_space = lambda *_a, **_kw: "sRGB"
        input_impl.video_types = video_types

        class _NodeOutput(tuple):
            def __new__(cls, *args, ui=None):
                obj = super().__new__(cls, args)
                obj.ui = ui
                return obj

        class _ComfyNode:
            hidden = None

        class _TypeFactory:
            def __init__(self, name="ANY"):
                self.name = name

            def Input(self, *args, **kwargs):
                return (self.name, args, kwargs)

            def Output(self, *args, **kwargs):
                return (self.name, args, kwargs)

        io_mod.ComfyNode = _ComfyNode
        io_mod.NodeOutput = _NodeOutput
        io_mod.Schema = lambda **kwargs: kwargs
        io_mod.Custom = lambda name: _TypeFactory(name)
        for name in ("String", "Int", "Float", "Boolean", "Combo", "Vae", "Latent", "Image", "Audio", "Model"):
            setattr(io_mod, name, _TypeFactory(name))
        io_mod.Hidden = SimpleNamespace(extra_pnginfo="extra_pnginfo", prompt="prompt", unique_id="unique_id")
        ui_mod.PreviewText = lambda text: {"text": text}
        latest.io = io_mod
        latest.ui = ui_mod
        latest._input_impl = input_impl
        comfy_api.latest = latest
        sys.modules["comfy_api"] = comfy_api
        sys.modules["comfy_api.latest"] = latest
        sys.modules["comfy_api.latest.io"] = io_mod
        sys.modules["comfy_api.latest.ui"] = ui_mod
        sys.modules["comfy_api.latest._input_impl"] = input_impl
        sys.modules["comfy_api.latest._input_impl.video_types"] = video_types


_bootstrap_comfy_or_stubs()

from h3_continuity import image_descriptions, llm, story_backend, story_check, story_vram, story_writer  # noqa: E402


def _reset_story_vram():
    with story_vram._STATE_LOCK:
        story_vram._RESIDENT = None
        story_vram._ACTIVE_AI_CALLS = 0
        story_vram._FAST_AI_HANDLES.clear()
        story_vram._AI_IDLE.set()
        story_vram._RELEASE_DONE = None
        story_vram.RELEASES.clear()
    story_vram.TURNS.clear()


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (120, 80, 40)).save(buf, format="PNG")
    return buf.getvalue()


class _FakeComfy:
    def __init__(self, busy=False):
        self._busy = busy
        self.cancelled = []

    def busy(self):
        return self._busy

    def cancel(self, prompt_id):
        self.cancelled.append(prompt_id)


class TurnInterruptAbortTests(unittest.TestCase):
    def setUp(self):
        _reset_story_vram()

    def tearDown(self):
        _reset_story_vram()

    def test_generate_via_http_aborts_real_streaming_socket_within_250ms_and_unblocks_release(self):
        """Cancelling H3C_StoryTurn closes the live SSE TCP socket, drains _ACTIVE_AI_CALLS, and unblocks release."""

        async def scenario():
            request_started = asyncio.Event()
            client_disconnected = asyncio.Event()
            unload_called = asyncio.Event()

            async def handle_completions(request):
                resp = web.StreamResponse(
                    status=200,
                    headers={"Content-Type": "text/event-stream"},
                )
                await resp.prepare(request)
                await resp.write(b'data: {"choices":[{"index":0,"delta":{"content":"Once "}}]}\n\n')
                request_started.set()
                try:
                    # Keep streaming slow tokens until the client closes the socket.
                    for _ in range(200):
                        await asyncio.sleep(0.05)
                        await resp.write(b'data: {"choices":[{"index":0,"delta":{"content":"more "}}]}\n\n')
                except (ConnectionResetError, asyncio.CancelledError, OSError):
                    client_disconnected.set()
                finally:
                    client_disconnected.set()
                return resp

            app = web.Application()
            app.router.add_post("/v1/chat/completions", handle_completions)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            base_url = f"http://127.0.0.1:{port}/v1"

            turn = story_vram.Turn()
            turn.ready.set()
            turn.owns_gpu.set()
            ended_ids = []

            async def fake_take_turn(comfy, write_id, report):
                story_vram.TURNS[write_id] = turn
                return turn

            def fake_end_turn(comfy, write_id):
                ended_ids.append(write_id)
                story_vram.TURNS.pop(write_id, None)
                turn.over.set()

            async def fake_unload(url, model, key=None, timeout=10):
                unload_called.set()
                return story_vram.UnloadResult(True, "Unloaded.", "unloaded")

            settings = {
                "base_url": base_url,
                "model": "qwen3-local",
                "pictures": False,
                "thinking": "off",
                "preferred_backend": "http",
            }
            try:
                with (
                    mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn),
                    mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn),
                    mock.patch.object(story_vram, "is_server_loaded", new=mock.AsyncMock(return_value=True)),
                    mock.patch.object(story_vram, "unload_with_status", side_effect=fake_unload),
                ):
                    gen_task = asyncio.create_task(
                        story_backend.generate_text("sys", "usr", settings=settings, comfy=_FakeComfy())
                    )
                    await asyncio.wait_for(request_started.wait(), timeout=2.0)
                    self.assertGreater(story_vram._ACTIVE_AI_CALLS, 0)
                    self.assertFalse(story_vram._AI_IDLE.is_set())

                    # Launch release while gen_task is still in flight holding _AI_IDLE;
                    # it must block on _AI_IDLE until turn interruption drains the active call.
                    story_vram.mark_resident(base_url, "qwen3-local")
                    release_task = asyncio.create_task(
                        story_vram._perform_release("next GPU prompt", interruptible=False)
                    )
                    await asyncio.sleep(0.05)
                    self.assertFalse(release_task.done(), "_perform_release should wait while _AI_IDLE is unset")
                    self.assertFalse(unload_called.is_set())

                    t0 = time.monotonic()
                    turn.interrupted.set()

                    with self.assertRaises(story_vram.TurnInterruptedError):
                        await gen_task
                    elapsed = time.monotonic() - t0

                    self.assertLess(elapsed, 0.25, f"Abort took {elapsed:.3f}s, expected < 0.25s")
                    await asyncio.wait_for(client_disconnected.wait(), timeout=1.0)
                    self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
                    self.assertTrue(story_vram._AI_IDLE.is_set())
                    self.assertEqual(len(ended_ids), 1)
                    self.assertEqual(story_vram.TURNS, {})

                    # Concurrent release task now unblocks and completes unload immediately.
                    released = await asyncio.wait_for(release_task, timeout=1.0)
                    self.assertTrue(released)
                    self.assertTrue(unload_called.is_set())
                    self.assertIsNone(story_vram.get_resident())
            finally:
                await runner.cleanup()

        asyncio.run(scenario())

    def test_generate_via_http_aborts_real_socket_before_response_headers_within_250ms(self):
        """Interrupting during prompt prefill (before HTTP response headers arrive) aborts < 250 ms and closes TCP."""

        async def scenario():
            request_started = asyncio.Event()
            client_disconnected = asyncio.Event()

            async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
                try:
                    header_bytes = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=2.0)
                    content_length = 0
                    for line in header_bytes.decode("latin1").split("\r\n"):
                        if line.lower().startswith("content-length:"):
                            content_length = int(line.split(":", 1)[1].strip())
                            break
                    if content_length > 0:
                        await asyncio.wait_for(reader.readexactly(content_length), timeout=2.0)
                    request_started.set()
                    # Stall before sending any HTTP response headers (simulating prompt prefill);
                    # wait until the client tears down the TCP socket.
                    while True:
                        chunk = await reader.read(1)
                        if not chunk:
                            break
                except (ConnectionResetError, asyncio.CancelledError, OSError):
                    pass
                finally:
                    client_disconnected.set()
                    writer.close()
                    with contextlib.suppress(Exception):
                        await writer.wait_closed()

            server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            base_url = f"http://127.0.0.1:{port}/v1"

            turn = story_vram.Turn()
            turn.ready.set()
            turn.owns_gpu.set()
            ended_ids = []

            async def fake_take_turn(comfy, write_id, report):
                story_vram.TURNS[write_id] = turn
                return turn

            def fake_end_turn(comfy, write_id):
                ended_ids.append(write_id)
                story_vram.TURNS.pop(write_id, None)
                turn.over.set()

            settings = {
                "base_url": base_url,
                "model": "qwen3-local",
                "pictures": False,
                "thinking": "off",
                "preferred_backend": "http",
            }
            try:
                with (
                    mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn),
                    mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn),
                ):
                    gen_task = asyncio.create_task(
                        story_backend.generate_text("sys", "usr", settings=settings, comfy=_FakeComfy())
                    )
                    await asyncio.wait_for(request_started.wait(), timeout=2.0)
                    self.assertGreater(story_vram._ACTIVE_AI_CALLS, 0)
                    self.assertFalse(story_vram._AI_IDLE.is_set())

                    t0 = time.monotonic()
                    turn.interrupted.set()

                    with self.assertRaises(story_vram.TurnInterruptedError):
                        await gen_task
                    elapsed = time.monotonic() - t0

                    self.assertLess(elapsed, 0.25, f"Pre-header abort took {elapsed:.3f}s, expected < 0.25s")
                    await asyncio.wait_for(client_disconnected.wait(), timeout=1.0)
                    self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
                    self.assertTrue(story_vram._AI_IDLE.is_set())
                    self.assertEqual(len(ended_ids), 1)
                    self.assertEqual(story_vram.TURNS, {})
            finally:
                server.close()
                await server.wait_closed()

        asyncio.run(scenario())

    def test_interrupted_before_connect_or_after_release_clear_does_not_mark_resident(self):
        """An interrupted call that fails before connecting or after release clears residency skips mark_resident."""

        async def scenario():
            # Case 1: turn already interrupted before llm.complete is dispatched -> never marks resident.
            turn_pre = story_vram.Turn()
            turn_pre.interrupted.set()

            async def fake_take_turn_pre(comfy, write_id, report):
                story_vram.TURNS[write_id] = turn_pre
                return turn_pre

            complete_mock = mock.AsyncMock(return_value="should not run")
            settings = {
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "qwen3-local",
                "pictures": False,
                "thinking": "off",
                "preferred_backend": "http",
            }
            with (
                mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn_pre),
                mock.patch.object(llm, "complete", new=complete_mock),
            ):
                with self.assertRaises(story_vram.TurnInterruptedError):
                    await story_backend.generate_text("sys", "usr", settings=settings, comfy=_FakeComfy())

            complete_mock.assert_not_called()
            self.assertIsNone(story_vram.get_resident())
            self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
            self.assertTrue(story_vram._AI_IDLE.is_set())

            # Case 2: fails before connecting (ChatError reached=False) + turn interrupted -> never marks resident.
            _reset_story_vram()
            turn_noconn = story_vram.Turn()

            async def fake_take_turn_noconn(comfy, write_id, report):
                story_vram.TURNS[write_id] = turn_noconn
                return turn_noconn

            async def fail_connect(*args, **kwargs):
                turn_noconn.interrupted.set()
                raise llm.ChatError("Can't reach 127.0.0.1:11434", reached=False)

            with (
                mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn_noconn),
                mock.patch.object(llm, "complete", side_effect=fail_connect),
            ):
                with self.assertRaises(story_vram.TurnInterruptedError):
                    await story_backend.generate_text("sys", "usr", settings=settings, comfy=_FakeComfy())

            self.assertIsNone(story_vram.get_resident())
            self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
            self.assertTrue(story_vram._AI_IDLE.is_set())

            # Case 3: release clears residency while call is in flight -> finally does NOT re-populate _RESIDENT.
            _reset_story_vram()
            turn_rel = story_vram.Turn()

            async def fake_take_turn_rel(comfy, write_id, report):
                story_vram.TURNS[write_id] = turn_rel
                return turn_rel

            async def slow_complete(*args, **kwargs):
                # Simulate a release clearing residency before abort finishes.
                story_vram.clear_resident()
                turn_rel.interrupted.set()
                await asyncio.sleep(10)
                return "never"

            with (
                mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn_rel),
                mock.patch.object(llm, "complete", side_effect=slow_complete),
            ):
                with self.assertRaises(story_vram.TurnInterruptedError):
                    await story_backend.generate_text("sys", "usr", settings=settings, comfy=_FakeComfy())

            self.assertIsNone(story_vram.get_resident())
            self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
            self.assertTrue(story_vram._AI_IDLE.is_set())

            # Case 4: pre-connect ValueError / OSError in llm.complete must not mark _RESIDENT.
            for exc in (ValueError("Invalid outbound URL"), OSError("Connection refused")):
                _reset_story_vram()
                turn_err = story_vram.Turn()

                async def fake_take_turn_err(comfy, write_id, report, _turn=turn_err):
                    story_vram.TURNS[write_id] = _turn
                    return _turn

                with (
                    mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn_err),
                    mock.patch.object(llm, "complete", side_effect=exc),
                ):
                    with self.assertRaises(type(exc)):
                        await story_backend.generate_text("sys", "usr", settings=settings, comfy=_FakeComfy())

                self.assertIsNone(story_vram.get_resident())
                self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
                self.assertTrue(story_vram._AI_IDLE.is_set())

        asyncio.run(scenario())

    def test_remote_non_local_http_behavior_unchanged(self):
        """Remote base_url does not acquire a turn or alter _ACTIVE_AI_CALLS."""

        async def scenario():
            take_turn_mock = mock.AsyncMock()
            settings = {
                "base_url": "https://api.example.com/v1",
                "model": "gpt-test",
                "pictures": False,
                "thinking": "off",
                "preferred_backend": "http",
            }
            with (
                mock.patch.object(story_vram, "on_this_pc", return_value=False),
                mock.patch.object(story_vram, "take_turn", new=take_turn_mock),
                mock.patch.object(llm, "complete", new=mock.AsyncMock(return_value="Remote reply")),
            ):
                reply = await story_backend.generate_text("sys", "usr", settings=settings, comfy=_FakeComfy())
            self.assertEqual(reply, "Remote reply")
            take_turn_mock.assert_not_called()
            self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
            self.assertIsNone(story_vram.get_resident())

        asyncio.run(scenario())

    def test_describe_continuity_aborts_local_candidate_within_250ms_and_skips_fallbacks(self):
        """Interrupting gpu_turn aborts active llm.complete in describe_continuity and skips fallback candidates."""

        async def scenario():
            wf = {
                "1": {
                    "class_type": "H3C_Story",
                    "inputs": {
                        "base_url": "http://127.0.0.1:11434/v1",
                        "model": "qwen3-vl",
                        "vision_base_url": "http://127.0.0.1:11434/v1",
                        "vision_model": "vision-primary",
                        "pictures": True,
                        "free_vram": True,
                        "thinking": "off",
                    },
                },
            }
            turn = story_vram.Turn()
            started = asyncio.Event()
            called_models = []
            local_vl_mock = mock.MagicMock(return_value=["qwen3.5_vl.safetensors"])
            ended = []

            async def fake_take_turn(comfy, identity, report):
                story_vram.TURNS[identity] = turn
                return turn

            def fake_end_turn(comfy, identity):
                ended.append(identity)
                story_vram.TURNS.pop(identity, None)
                turn.over.set()

            async def slow_complete(url, model, messages, **kwargs):
                called_models.append(model)
                started.set()
                await asyncio.sleep(10)
                return '{"continuity_facts": "never", "conflicting_phrases": []}'

            with (
                mock.patch.object(story_vram, "Comfy", return_value=_FakeComfy(busy=False)),
                mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn),
                mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn),
                mock.patch.object(image_descriptions, "has_vision", new=mock.AsyncMock(return_value=True)),
                mock.patch.object(image_descriptions, "local_vision_models", new=local_vl_mock),
                mock.patch.object(image_descriptions.llm, "complete", side_effect=slow_complete),
                mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            ):
                task = asyncio.create_task(
                    image_descriptions.describe_continuity(
                        [{"kind": "guide", "scope": "full"}],
                        None,
                        wf,
                        state={},
                        extract_fn=lambda _s, _f: _png_bytes(),
                        target_prompt="Mira stands by the window.",
                    )
                )
                await asyncio.wait_for(started.wait(), timeout=2.0)
                self.assertEqual(story_vram._ACTIVE_AI_CALLS, 1)
                self.assertFalse(story_vram._AI_IDLE.is_set())

                t0 = time.monotonic()
                turn.interrupted.set()
                with self.assertRaises(story_vram.TurnInterruptedError):
                    await task
                elapsed = time.monotonic() - t0

            self.assertLess(elapsed, 0.25, f"Abort took {elapsed:.3f}s, expected < 0.25s")
            self.assertEqual(called_models, ["vision-primary"])
            local_vl_mock.assert_not_called()
            self.assertEqual(story_vram._ACTIVE_AI_CALLS, 0)
            self.assertTrue(story_vram._AI_IDLE.is_set())
            self.assertEqual(len(ended), 1)

        asyncio.run(scenario())

    def test_story_writer_write_story_and_ripple_stop_on_turn_interrupt_and_report_ended(self):
        """write_story and ripple_downstream propagate TurnInterruptedError and WriterJobs._runner sets story_vram.ENDED."""

        async def scenario():
            timeline = {
                "version": 1,
                "prompt": "",
                "story": {"title": "Test", "premise": "Premise", "prompt_detail": "simple"},
                "boxes": [
                    {"id": "b1", "frames": 81, "prompt": "", "beat": "Beat 1"},
                    {"id": "b2", "frames": 81, "prompt": "", "beat": "Beat 2"},
                    {"id": "b3", "frames": 81, "prompt": "", "beat": "Beat 3"},
                ],
            }

            # 1. write_story via WriterJobs._runner
            called_write = []

            async def fake_expand_write(working, bid, **kwargs):
                called_write.append(bid)
                if bid == "b2":
                    raise story_vram.TurnInterruptedError()
                updated = {**working, "boxes": [dict(b) for b in working["boxes"]]}
                for box in updated["boxes"]:
                    if box["id"] == bid:
                        box["prompt"] = f"Expanded {bid}"
                return {"timeline": updated, "cast_changes": {}, "notes": []}

            jobs = story_writer.WriterJobs(comfy=_FakeComfy())
            with mock.patch.object(story_writer, "expand_clip", side_effect=fake_expand_write):
                launched = jobs._launch(
                    "write",
                    "proj-1",
                    lambda job: story_writer.write_story(
                        timeline,
                        scope="empty_prompts",
                        backend_ctx={"job": job},
                    ),
                )
                job = jobs.jobs[launched["job_id"]]
                await job.task

            self.assertEqual(called_write, ["b1", "b2"])
            self.assertEqual(job.state, "failed")
            self.assertEqual(job.error, story_vram.ENDED)
            self.assertIsNotNone(job.result)
            self.assertEqual(job.result["expanded_box_ids"], ["b1"])

            # 2. ripple_downstream via WriterJobs._runner
            called_ripple = []

            async def fake_expand_ripple(working, bid, **kwargs):
                called_ripple.append(bid)
                if bid == "b2":
                    raise story_vram.TurnInterruptedError()
                updated = {**working, "boxes": [dict(b) for b in working["boxes"]]}
                for box in updated["boxes"]:
                    if box["id"] == bid:
                        box["prompt"] = f"Rippled {bid}"
                return {"timeline": updated, "cast_changes": {}, "notes": []}

            ripple_tl = {
                "version": 1,
                "prompt": "",
                "story": {"title": "Test", "premise": "Premise", "prompt_detail": "simple"},
                "boxes": [
                    {"id": "b0", "frames": 81, "prompt": "Start", "beat": "Beat 0"},
                    {"id": "b1", "frames": 81, "prompt": "Old 1", "beat": "Beat 1", "story_outdated": True},
                    {"id": "b2", "frames": 81, "prompt": "Old 2", "beat": "Beat 2", "story_outdated": True},
                    {"id": "b3", "frames": 81, "prompt": "Old 3", "beat": "Beat 3", "story_outdated": True},
                ],
            }
            with mock.patch.object(story_writer, "expand_clip", side_effect=fake_expand_ripple):
                launched_r = jobs._launch(
                    "ripple",
                    "proj-1",
                    lambda job: story_writer.ripple_downstream(
                        ripple_tl,
                        "b0",
                        include_protected=True,
                        all_later=True,
                        backend_ctx={"job": job},
                    ),
                )
                rjob = jobs.jobs[launched_r["job_id"]]
                await rjob.task

            self.assertEqual(called_ripple, ["b1", "b2"])
            self.assertEqual(rjob.state, "failed")
            self.assertEqual(rjob.error, story_vram.ENDED)
            self.assertIsNotNone(rjob.result)
            self.assertEqual(rjob.result["updated"], ["b1"])

        asyncio.run(scenario())

    def test_story_check_run_stops_on_turn_interrupt_and_sets_stopped_and_ended(self):
        """story_check.run halts remaining boxes, preserves saved checks, sets job.stopped=True and error=ENDED."""

        async def scenario():
            boxes = [SimpleNamespace(id="b1"), SimpleNamespace(id="b2"), SimpleNamespace(id="b3")]
            ctx = SimpleNamespace(
                timeline=SimpleNamespace(boxes=boxes),
                boxes=["b1", "b2", "b3"],
                rendered={
                    "b1": {"stem": "b1", "video": {"fps": 16}},
                    "b2": {"stem": "b2", "video": {"fps": 16}},
                    "b3": {"stem": "b3", "video": {"fps": 16}},
                },
                vision_model="qwen3-vl",
                folder="/tmp/unused",
                notes=[],
                settings={"base_url": "http://127.0.0.1:11434/v1"},
            )
            job = story_check.CheckJob(ctx)
            jobs = SimpleNamespace(comfy=_FakeComfy(), watch=None)
            asked_boxes = []
            saved_boxes = []

            async def fake_ask(j, messages, reply_format):
                idx_label = messages[1]["content"]
                asked_boxes.append(idx_label)
                if idx_label == "box-1":
                    raise story_vram.TurnInterruptedError()
                return '{"problems": []}'

            with (
                mock.patch.object(story_check, "frame_picks", return_value=[(0, 0)]),
                mock.patch.object(story_check.check_frames, "read", return_value=[object()]),
                mock.patch.object(story_check, "_drift", return_value=None),
                mock.patch.object(story_check, "_holds", return_value=None),
                mock.patch.object(story_check, "_continuity_metrics", return_value=None),
                mock.patch.object(story_check.rules, "previous_index", return_value=None),
                mock.patch.object(
                    story_check,
                    "request",
                    side_effect=lambda _c, idx, *_a: (
                        [{"role": "system", "content": "sys"}, {"role": "user", "content": f"box-{idx}"}],
                        None,
                        set(),
                        0,
                    ),
                ),
                mock.patch.object(story_check, "_ask", side_effect=fake_ask),
                mock.patch.object(story_check, "parse", return_value=[]),
                mock.patch.object(story_check.box_checks, "record", return_value={"ok": True}),
                mock.patch.object(
                    story_check.box_checks,
                    "save",
                    side_effect=lambda _folder, box_id, _rec: saved_boxes.append(box_id),
                ),
            ):
                await story_check.run(jobs, job)

            self.assertEqual(asked_boxes, ["box-0", "box-1"])
            self.assertEqual(saved_boxes, ["b1"])
            self.assertTrue(job.stopped)
            self.assertEqual(job.state, "failed")
            self.assertEqual(job.error, story_check.ENDED)

        asyncio.run(scenario())

    def test_image_descriptions_handle_returns_clean_json_note_on_turn_interrupt(self):
        """image_descriptions.handle catches TurnInterruptedError and returns a clean JSON response with a note."""

        async def scenario():
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fh:
                fh.write(_png_bytes())
                img_path = fh.name
            try:
                body = {"purpose": image_descriptions.IDENTITY, "force": True, "settings": {}}
                save_mock = mock.MagicMock()
                with (
                    mock.patch.object(
                        image_descriptions,
                        "source_file",
                        return_value=(img_path, "sha256:test-image", None),
                    ),
                    mock.patch.object(image_descriptions, "lookup", return_value=None),
                    mock.patch.object(image_descriptions, "save", new=save_mock),
                    mock.patch.object(story_backend, "resolve_backend", return_value="http"),
                    mock.patch.object(
                        story_backend,
                        "generate_text",
                        new=mock.AsyncMock(side_effect=story_vram.TurnInterruptedError()),
                    ),
                ):
                    result = await image_descriptions.handle(body)

                self.assertTrue(result["ok"])
                self.assertEqual(result["description"]["source"], "sha256:test-image")
                self.assertEqual(result["description"]["text"], "")
                self.assertTrue(any(story_vram.ENDED in note for note in result["notes"]))
                save_mock.assert_not_called()
            finally:
                if os.path.exists(img_path):
                    os.unlink(img_path)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
