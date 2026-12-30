"""Unit tests for h3_continuity.story_vram smart VRAM tracking, probes, hooks, and release gate."""

import asyncio
import copy
import json
import threading
import time
import types
import unittest
import uuid
from unittest import mock

import aiohttp

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.model_management as model_management  # noqa: E402
import nodes  # noqa: E402

from h3_continuity import story_vram, vram_fit  # noqa: E402
from h3_continuity.timeline_api import native_queue  # noqa: E402


def _reset_story_vram():
    with story_vram._STATE_LOCK:
        story_vram._RESIDENT = None
        story_vram._ACTIVE_AI_CALLS = 0
        story_vram._FAST_AI_HANDLES.clear()
        story_vram._AI_IDLE.set()
        story_vram._RELEASE_DONE = None
        story_vram.RELEASES.clear()
    story_vram.TURNS.clear()


class _FakeQueue:
    def __init__(self):
        self.running = []
        self.waiting = []
        self.history = {}
        self.deleted_history = []
        self.deleted_queue = []
        self.puts = []

    def put(self, item):
        self.puts.append(item)
        self.waiting.append(item)
        self.waiting.sort(key=lambda row: row[0])

    def delete_queue_item(self, predicate):
        kept = []
        removed = False
        for row in self.waiting:
            if not removed and predicate(row):
                self.deleted_queue.append(row[1])
                removed = True
            else:
                kept.append(row)
        self.waiting = kept
        return removed

    def get_current_queue_volatile(self):
        return list(self.running), list(self.waiting)

    def get_history(self, prompt_id=None):
        if prompt_id is None:
            return dict(self.history)
        return {prompt_id: self.history[prompt_id]} if prompt_id in self.history else {}

    def delete_history_item(self, prompt_id):
        self.deleted_history.append(prompt_id)
        self.history.pop(prompt_id, None)


class _FakeLoop:
    def __init__(self):
        self.scheduled = []

    def call_soon_threadsafe(self, fn, *args):
        return fn(*args)

    def call_later(self, delay, fn, *args):
        self.scheduled.append((delay, fn, args))
        fn(*args)


class _FakeServer:
    def __init__(self, number=5):
        self.number = number
        self.prompt_queue = _FakeQueue()
        self.loop = _FakeLoop()
        self.handlers = []

    def add_on_prompt_handler(self, handler):
        self.handlers.append(handler)


class _FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def text(self, errors="replace"):
        if isinstance(self._payload, str):
            return self._payload
        return json.dumps(self._payload)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self, routes, headers=None):
        self._routes = routes
        self.headers = headers or {}
        self.calls = []

    def request(self, method, url, json=None, headers=None, allow_redirects=True):
        self.calls.append((method, url, json))
        for suffix, response in self._routes.items():
            if url.endswith(suffix):
                if isinstance(response, BaseException):
                    raise response
                status, payload = response
                return _FakeResponse(status, payload)
        return _FakeResponse(404, {"error": "not found"})

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _gpu_prompt():
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "big.safetensors"}},
        "2": {"class_type": "KSampler", "inputs": {"model": ["1", 0]}},
    }


def _textgen_prompt():
    return {
        "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen.safetensors", "device": "default"}},
        "2": {"class_type": "TextGenerateV2", "inputs": {"clip": ["1", 0]}},
    }


def _story_turn_prompt(write_id="w1"):
    return {"h3c_turn": {"class_type": story_vram.TURN, "inputs": {"write": write_id}}}


class TestResidentTrackerAndPrimitives(unittest.TestCase):
    def setUp(self):
        _reset_story_vram()

    def tearDown(self):
        _reset_story_vram()

    def test_resident_tracker_mark_get_clear_expected_guard(self):
        self.assertIsNone(story_vram.get_resident())
        r1 = story_vram.mark_resident("  http://LOCALHOST:11434/v1  ", "qwen3:8b", key="secret-key")
        self.assertEqual(r1.base_url, "http://LOCALHOST:11434/v1")
        self.assertEqual(r1.host, "localhost:11434")
        self.assertEqual(r1.model, "qwen3:8b")
        self.assertEqual(r1.key, "secret-key")
        self.assertEqual(story_vram.get_resident(), r1)

        r2 = story_vram.mark_resident("http://127.0.0.1:8000/v1", "llama3")
        story_vram.clear_resident(expected=r1)
        self.assertEqual(story_vram.get_resident(), r2)

        story_vram.clear_resident(expected=r2)
        self.assertIsNone(story_vram.get_resident())

        story_vram.mark_resident("http://127.0.0.1:8000/v1", "llama3")
        story_vram.clear_resident(None)
        self.assertIsNone(story_vram.get_resident())

    def test_try_enter_fast_local_ai_atomic_guards(self):
        res = story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        comfy_idle = types.SimpleNamespace(busy=lambda: False)
        comfy_busy = types.SimpleNamespace(busy=lambda: True)

        self.assertFalse(story_vram.has_active_local_ai())
        self.assertTrue(story_vram._AI_IDLE.is_set())

        # Busy ComfyUI -> rejected
        self.assertFalse(story_vram.try_enter_fast_local_ai(res, comfy_busy))
        self.assertFalse(story_vram.has_active_local_ai())

        # Wrong expected resident -> rejected
        other = story_vram.ResidentLLM("http://localhost:11434/v1", "other", None, "localhost:11434", 0.0)
        self.assertFalse(story_vram.try_enter_fast_local_ai(other, comfy_idle))

        # Release in flight -> rejected
        story_vram._RELEASE_DONE = threading.Event()
        self.assertFalse(story_vram.try_enter_fast_local_ai(res, comfy_idle))
        story_vram._RELEASE_DONE = None

        # Clean conditions -> succeeds atomically and returns a tracked cooperative abort handle
        handle = story_vram.try_enter_fast_local_ai(res, comfy_idle)
        self.assertTrue(handle)
        self.assertIsInstance(handle, story_vram.FastLocalAIHandle)
        self.assertIsInstance(handle.interrupted, threading.Event)
        self.assertFalse(handle.interrupted.is_set())
        self.assertIn(handle, story_vram._FAST_AI_HANDLES)
        self.assertTrue(story_vram.has_active_local_ai())
        self.assertFalse(story_vram._AI_IDLE.is_set())

        story_vram.exit_active_local_ai(handle)
        self.assertNotIn(handle, story_vram._FAST_AI_HANDLES)
        self.assertFalse(story_vram.has_active_local_ai())
        self.assertTrue(story_vram._AI_IDLE.is_set())

        # Non-empty TURNS keeps has_active_local_ai() True
        story_vram.TURNS["w1"] = story_vram.Turn()
        self.assertTrue(story_vram.has_active_local_ai())
        story_vram.TURNS.clear()
        self.assertFalse(story_vram.has_active_local_ai())


class TestServerLoadedProbes(unittest.TestCase):
    def setUp(self):
        _reset_story_vram()

    def tearDown(self):
        _reset_story_vram()

    def test_is_server_loaded_all_four_servers_and_unknown_failures(self):
        def run_probe(routes, model="qwen3:8b", key=None):
            res = story_vram.ResidentLLM("http://localhost:8000/v1", model, key, "localhost:8000", 0.0)
            session = _FakeSession(routes)
            with mock.patch.object(aiohttp, "ClientSession", return_value=session):
                return asyncio.run(story_vram.is_server_loaded(res))

        # 1. Unsloth Studio
        self.assertTrue(
            run_probe(
                {
                    "/api/health": (200, {"service": "Unsloth UI Backend"}),
                    "/v1/status": (200, {"active_model": "Qwen3", "model_identifier": "unsloth/qwen3"}),
                }
            )
        )
        self.assertFalse(
            run_probe(
                {
                    "/api/health": (200, {"service": "Unsloth UI Backend"}),
                    "/v1/status": (200, {"active_model": None}),
                }
            )
        )

        # 2. Strata
        self.assertTrue(
            run_probe(
                {
                    "/api/health": (200, {"service": "strata"}),
                    "/v1/status": (200, {"loaded": True, "model": "qwen3"}),
                }
            )
        )
        self.assertFalse(
            run_probe(
                {
                    "/api/health": (200, {"service": "strata"}),
                    "/v1/status": (200, {"loaded": False}),
                }
            )
        )

        # 3. LM Studio
        self.assertTrue(
            run_probe(
                {
                    "/api/v1/models": (
                        200,
                        {"models": [{"key": "qwen3:8b", "loaded_instances": [{"id": "inst-1"}]}]},
                    )
                },
                model="qwen3:8b",
            )
        )
        self.assertFalse(
            run_probe(
                {
                    "/api/v1/models": (
                        200,
                        {"models": [{"key": "qwen3:8b", "loaded_instances": []}]},
                    )
                },
                model="qwen3:8b",
            )
        )

        # 4. Ollama (/api/version -> /api/ps)
        # Exact match
        self.assertTrue(
            run_probe(
                {
                    "/api/version": (200, {"version": "0.6.0"}),
                    "/api/ps": (200, {"models": [{"name": "qwen3:8b", "size_vram": 5_000_000_000}]}),
                },
                model="qwen3:8b",
            )
        )
        # Implicit :latest normalization
        self.assertTrue(
            run_probe(
                {
                    "/api/version": (200, {"version": "0.6.0"}),
                    "/api/ps": (200, {"models": [{"name": "llama3:latest", "size_vram": 4_000_000_000}]}),
                },
                model="llama3",
            )
        )
        # CPU-only (size_vram == 0) -> False
        self.assertFalse(
            run_probe(
                {
                    "/api/version": (200, {"version": "0.6.0"}),
                    "/api/ps": (200, {"models": [{"name": "llama3:latest", "size_vram": 0}]}),
                },
                model="llama3",
            )
        )
        # Absent from /api/ps -> False
        self.assertFalse(
            run_probe(
                {
                    "/api/version": (200, {"version": "0.6.0"}),
                    "/api/ps": (200, {"models": []}),
                },
                model="llama3",
            )
        )

        # 5. Auth error, unknown server, TimeoutError, aiohttp.ClientError -> None
        self.assertIsNone(run_probe({"/api/health": (401, {"error": "unauthorized"})}))
        self.assertIsNone(run_probe({"/api/v1/models": (403, {"error": "forbidden"})}))
        self.assertIsNone(run_probe({}))
        self.assertIsNone(run_probe({"/api/health": TimeoutError("timed out")}))
        self.assertIsNone(run_probe({"/api/health": aiohttp.ClientError("refused")}))


class TestPromptHookAndGateEnqueue(unittest.TestCase):
    def setUp(self):
        _reset_story_vram()
        self.server = _FakeServer(number=5)
        self._server_mod = types.ModuleType("server")
        self._server_mod.PromptServer = types.SimpleNamespace(instance=self.server)

    def tearDown(self):
        _reset_story_vram()

    def test_on_prompt_handler_idle_zero_cost_and_cold_start_active_ai(self):
        payload = {"prompt": _gpu_prompt(), "extra_data": {"k": "v"}}
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch.object(vram_fit, "estimate_prompt_vram") as est_mock,
        ):
            out = story_vram.on_prompt_handler(payload)
            self.assertIs(out, payload)
            self.assertNotIn("prompt_id", out)
            self.assertEqual(self.server.prompt_queue.puts, [])
            est_mock.assert_not_called()

        # Cold-start: _RESIDENT is None, but _ACTIVE_AI_CALLS > 0 -> DOES mint UUID & enqueue gate
        story_vram.enter_active_local_ai()
        payload2 = {"prompt": _gpu_prompt(), "extra_data": {"k": "v"}}
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch.object(vram_fit, "should_unload_local_llm") as fit_mock,
        ):
            out2 = story_vram.on_prompt_handler(payload2)
            self.assertIn("prompt_id", out2)
            self.assertEqual(str(uuid.UUID(out2["prompt_id"])), out2["prompt_id"])
            self.assertEqual(len(self.server.prompt_queue.puts), 1)
            fit_mock.assert_not_called()
        story_vram.exit_active_local_ai()

        # Cold-start via non-empty TURNS (waiting in take_turn) -> ALSO enqueues gate
        self.server.prompt_queue.puts.clear()
        self.server.prompt_queue.waiting.clear()
        story_vram.TURNS["w1"] = story_vram.Turn()
        payload3 = {"prompt": _gpu_prompt()}
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
        ):
            out3 = story_vram.on_prompt_handler(payload3)
            self.assertIn("prompt_id", out3)
            self.assertEqual(len(self.server.prompt_queue.puts), 1)

    def test_on_prompt_handler_heap_ordering_all_three_modes_and_uuid_handling(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        tight_est = vram_fit.PromptVramEstimate(True, False, 10 * vram_fit.GIB, False, "image")

        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=tight_est),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")) as fit_mock,
        ):
            # 1. Back-of-queue (server.number = 5 -> gate_number = 4.5 < 5)
            orig_prompt = _gpu_prompt()
            orig_extra = {"client": "test"}
            body_back = {"prompt": copy.deepcopy(orig_prompt), "extra_data": copy.deepcopy(orig_extra)}
            story_vram.on_prompt_handler(body_back)
            self.assertEqual(self.server.number, 5)
            self.assertEqual(body_back["prompt"], orig_prompt)
            self.assertEqual(body_back["extra_data"], orig_extra)
            self.assertEqual(str(uuid.UUID(body_back["prompt_id"])), body_back["prompt_id"])
            self.assertEqual(self.server.prompt_queue.puts[-1][0], 4.5)

            # 2. front=True (server.number = 5 -> gate_number = -5.5; caller UUID preserved)
            # Note: queue is now non-empty (busy), so should_unload_local_llm MUST NOT be called on aiohttp!
            fit_mock.reset_mock()
            caller_uuid = str(uuid.uuid4())
            body_front = {"prompt": _gpu_prompt(), "front": True, "prompt_id": caller_uuid}
            story_vram.on_prompt_handler(body_front)
            self.assertEqual(body_front["prompt_id"], caller_uuid)
            self.assertEqual(self.server.prompt_queue.puts[-1][0], -5.5)
            fit_mock.assert_not_called()

            # 3. Explicit "number": 10 -> gate_number = 10 - 1e-4 < 10
            body_num = {"prompt": _gpu_prompt(), "number": 10}
            story_vram.on_prompt_handler(body_num)
            self.assertAlmostEqual(self.server.prompt_queue.puts[-1][0], 10 - 1e-4)

            # 4. _internal_validation ContextVar True -> skips queueing gate
            count_before = len(self.server.prompt_queue.puts)
            tok = native_queue._internal_validation.set(True)
            try:
                story_vram.on_prompt_handler({"prompt": _gpu_prompt()})
            finally:
                native_queue._internal_validation.reset(tok)
            self.assertEqual(len(self.server.prompt_queue.puts), count_before)

        # 5. Idle queue + no active AI + should_unload == False -> skips queueing gate completely
        self.server.prompt_queue.puts.clear()
        self.server.prompt_queue.waiting.clear()
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=tight_est),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(False, "fit")) as fit_mock2,
        ):
            body_fit = {"prompt": _gpu_prompt()}
            story_vram.on_prompt_handler(body_fit)
            self.assertEqual(self.server.prompt_queue.puts, [])
            fit_mock2.assert_called_once()

    def test_on_prompt_handler_malformed_inputs_and_zero_front_number(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        tight_est = vram_fit.PromptVramEstimate(True, False, 10 * vram_fit.GIB, False, "image")
        self.server.number = 0

        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=tight_est),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
        ):
            # Non-dict json_data
            self.assertEqual(story_vram.on_prompt_handler("not-a-dict"), "not-a-dict")
            self.assertIsNone(story_vram.on_prompt_handler(None))

            # Malformed / uppercase / non-string prompt_id -> untouched, 0 gates
            for bad_id in ("not-a-uuid", str(uuid.uuid4()).upper(), 12345, ["x"]):
                body = {"prompt": _gpu_prompt(), "prompt_id": bad_id, "extra_data": {"a": 1}}
                snap = copy.deepcopy(body)
                out = story_vram.on_prompt_handler(body)
                self.assertEqual(out, snap)

            # Invalid "number": "bad" or bool -> untouched, 0 gates
            for bad_num in ("bad", True, None):
                body = {"prompt": _gpu_prompt(), "number": bad_num}
                snap = copy.deepcopy(body)
                out = story_vram.on_prompt_handler(body)
                self.assertEqual(out, snap)
            self.assertEqual(self.server.prompt_queue.puts, [])

            # front=True with server.number == 0 -> gate_number == -0.5 < 0
            body_zero = {"prompt": _gpu_prompt(), "front": True}
            story_vram.on_prompt_handler(body_zero)
            self.assertEqual(len(self.server.prompt_queue.puts), 1)
            self.assertEqual(self.server.prompt_queue.puts[0][0], -0.5)

    def test_comfy_queue_enqueues_release_gate_for_gpu_prompt_and_skips_story_turn(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        fake_execution = types.ModuleType("execution")

        async def fake_validate(prompt_id, prompt, outputs):
            return (True, None, list(prompt.keys()), {})

        fake_execution.validate_prompt = fake_validate
        gpu_est = vram_fit.PromptVramEstimate(True, False, 8 * vram_fit.GIB, False, "image")

        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod, "execution": fake_execution}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
        ):
            # 1. TextGenerateV2 prompt with front=True at server.number=5 -> number=-5, gate=-5.5
            with mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=gpu_est):
                pid = asyncio.run(story_vram.Comfy().queue(_textgen_prompt(), front=True))
            self.assertEqual(len(self.server.prompt_queue.puts), 2)
            gate_item, target_item = self.server.prompt_queue.puts[0], self.server.prompt_queue.puts[1]
            self.assertEqual(gate_item[0], -5.5)
            self.assertEqual(gate_item[2]["h3c_release"]["class_type"], story_vram.RELEASE)
            self.assertEqual(target_item[0], -5)
            self.assertEqual(target_item[1], pid)

            # 2. H3C_StoryTurn prompt -> queues ONLY H3C_StoryTurn (no release gate)
            self.server.prompt_queue.puts.clear()
            turn_pid = asyncio.run(story_vram.Comfy().queue(_story_turn_prompt("w1")))
            self.assertEqual(len(self.server.prompt_queue.puts), 1)
            self.assertEqual(self.server.prompt_queue.puts[0][1], turn_pid)
            self.assertEqual(self.server.prompt_queue.puts[0][2]["h3c_turn"]["class_type"], story_vram.TURN)

    def test_register_prompt_hook_idempotent_and_guards(self):
        self.assertFalse(story_vram.register_prompt_hook(None))
        self.assertFalse(story_vram.register_prompt_hook(object()))
        self.assertTrue(story_vram.register_prompt_hook(self.server))
        self.assertFalse(story_vram.register_prompt_hook(self.server))
        self.assertEqual(self.server.handlers, [story_vram.on_prompt_handler])


class TestReleaseForGateAndPerformRelease(unittest.TestCase):
    def setUp(self):
        _reset_story_vram()
        self.server = _FakeServer(number=5)
        self._server_mod = types.ModuleType("server")
        self._server_mod.PromptServer = types.SimpleNamespace(instance=self.server)

    def tearDown(self):
        _reset_story_vram()

    def _register_gate(self, target_id="target-1", gate_id="gate-1", *, created_at=None, estimate=None):
        est = estimate or vram_fit.PromptVramEstimate(True, False, 10 * vram_fit.GIB, False, "image")
        rel_id = f"rel-{uuid.uuid4()}"
        story_vram.RELEASES[rel_id] = story_vram.ReleaseRequest(
            target_prompt_id=target_id,
            gate_prompt_id=gate_id,
            estimate=est,
            created_at=time.monotonic() if created_at is None else created_at,
        )
        return rel_id

    def test_release_for_gate_unloads_when_tight_and_skips_when_fit_or_already_unloaded(self):
        # 1. Target in waiting + tight VRAM -> unloads, clears _RESIDENT, schedules history cleanup
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        self.server.prompt_queue.waiting.append((5, "target-1", _gpu_prompt(), {}, ["2"], {}))
        rel_id = self._register_gate(target_id="target-1", gate_id="gate-1")

        unload_mock = mock.AsyncMock(return_value="Ollama unloaded the model.")
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload (tight)")),
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            asyncio.run(story_vram.release_for_gate(rel_id))

        unload_mock.assert_awaited_once()
        self.assertIsNone(story_vram.get_resident())
        self.assertIn("gate-1", self.server.prompt_queue.deleted_history)

        # Second gate after first unloaded -> instant no-op
        rel_id_2 = self._register_gate(target_id="target-1", gate_id="gate-2")
        unload_mock.reset_mock()
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            asyncio.run(story_vram.release_for_gate(rel_id_2))
        unload_mock.assert_not_awaited()
        self.assertIn("gate-2", self.server.prompt_queue.deleted_history)

        # 2. Target in waiting + live fit -> skips unload, preserves _RESIDENT, schedules cleanup
        res = story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        rel_id_fit = self._register_gate(target_id="target-1", gate_id="gate-fit")
        unload_mock.reset_mock()
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(False, "fit (24.0 >= 15.5)")),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            asyncio.run(story_vram.release_for_gate(rel_id_fit))
        unload_mock.assert_not_awaited()
        self.assertEqual(story_vram.get_resident(), res)
        self.assertIn("gate-fit", self.server.prompt_queue.deleted_history)

        # 3. Server already unloaded (is_server_loaded -> False) -> clears _RESIDENT, skips unload
        rel_id_gone = self._register_gate(target_id="target-1", gate_id="gate-gone")
        unload_mock.reset_mock()
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=False)),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            asyncio.run(story_vram.release_for_gate(rel_id_gone))
        unload_mock.assert_not_awaited()
        self.assertIsNone(story_vram.get_resident())

    def test_release_for_gate_validation_timeout_cancel_cold_start_and_unload_error(self):
        # 1. Target never appears within TARGET_APPEAR_GRACE_SECONDS -> skips unload, keeps _RESIDENT
        res = story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        rel_timeout = self._register_gate(target_id="missing-1", gate_id="gate-timeout")
        unload_mock = mock.AsyncMock(return_value="unloaded")
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "TARGET_APPEAR_GRACE_SECONDS", 0.03),
            mock.patch.object(story_vram, "TARGET_POLL_SECONDS", 0.01),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            asyncio.run(story_vram.release_for_gate(rel_timeout))
        unload_mock.assert_not_awaited()
        self.assertEqual(story_vram.get_resident(), res)
        self.assertIn("gate-timeout", self.server.prompt_queue.deleted_history)

        # 2. Target already "done" -> skips unload, keeps _RESIDENT
        self.server.prompt_queue.history["done-1"] = {"status": {}}
        rel_done = self._register_gate(target_id="done-1", gate_id="gate-done")
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            asyncio.run(story_vram.release_for_gate(rel_done))
        unload_mock.assert_not_awaited()
        self.assertEqual(story_vram.get_resident(), res)

        # 3. Target cancelled (now >= deadline) -> instant skip, keeps _RESIDENT
        rel_cancel = self._register_gate(
            target_id="cancelled-1", gate_id="gate-cancel", created_at=time.monotonic() - 10.0
        )
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            asyncio.run(story_vram.release_for_gate(rel_cancel))
        unload_mock.assert_not_awaited()
        self.assertEqual(story_vram.get_resident(), res)

        # 4. Cold-start race: _RESIDENT starts None while _ACTIVE_AI_CALLS=1;
        # background task calls mark_resident() BEFORE exit_active_local_ai() -> gate unloads it!
        _reset_story_vram()
        self.server.prompt_queue.waiting.append((5, "cold-target", _gpu_prompt(), {}, ["2"], {}))
        story_vram.enter_active_local_ai()
        rel_cold = self._register_gate(target_id="cold-target", gate_id="gate-cold")

        async def run_cold_start():
            async def finish_ai():
                await asyncio.sleep(0.03)
                story_vram.mark_resident("http://localhost:11434/v1", "cold-model")
                story_vram.exit_active_local_ai()

            task = asyncio.create_task(finish_ai())
            await story_vram.release_for_gate(rel_cold)
            await task

        unload_cold = mock.AsyncMock(return_value="Ollama unloaded the model.")
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload", unload_cold),
        ):
            asyncio.run(run_cold_start())
        unload_cold.assert_awaited_once_with("http://localhost:11434/v1", "cold-model", None)
        self.assertIsNone(story_vram.get_resident())

        # 5. Unload exception -> logs scrubbed warning, keeps _RESIDENT set, does NOT raise
        broken_res = story_vram.mark_resident("http://localhost:11434/v1", "broken-model", key="my-secret-key")
        rel_err = self._register_gate(target_id="cold-target", gate_id="gate-err")
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload", mock.AsyncMock(side_effect=RuntimeError("boom my-secret-key"))),
            self.assertLogs(story_vram._log, level="WARNING") as logs,
        ):
            asyncio.run(story_vram.release_for_gate(rel_err))
        self.assertEqual(story_vram.get_resident(), broken_res)
        self.assertFalse(story_vram.is_releasing())
        self.assertTrue(any("my-secret-key" not in line and "[key]" in line for line in logs.output))

    def test_perform_release_serializes_concurrent_callers_single_unload(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")

        async def run_concurrent():
            started = asyncio.Event()
            release_now = asyncio.Event()
            second_returned_early = False
            unload_calls = 0

            async def slow_unload(base_url, model, key=None):
                nonlocal unload_calls
                unload_calls += 1
                started.set()
                await release_now.wait()
                return "Ollama unloaded the model."

            with (
                mock.patch.object(story_vram, "RELEASE_WAIT_POLL_SECONDS", 0.01),
                mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
                mock.patch.object(story_vram, "unload", side_effect=slow_unload),
            ):
                t1 = asyncio.create_task(story_vram._perform_release("first", interruptible=True))
                await started.wait()
                t2 = asyncio.create_task(story_vram._perform_release("second", interruptible=False))
                await asyncio.sleep(0.03)
                if t2.done():
                    second_returned_early = True
                release_now.set()
                r1, r2 = await asyncio.gather(t1, t2)
            return r1, r2, unload_calls, second_returned_early

        r1, r2, unload_calls, second_returned_early = asyncio.run(run_concurrent())
        self.assertTrue(r1)
        self.assertFalse(r2)
        self.assertEqual(unload_calls, 1)
        self.assertFalse(second_returned_early)
        self.assertFalse(story_vram.is_releasing())

    def test_perform_release_interrupt_unblocks_waiter_and_clears_lock(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        self.server.prompt_queue.waiting.append((5, "int-target", _gpu_prompt(), {}, ["2"], {}))
        rel_id = self._register_gate(target_id="int-target", gate_id="gate-int")

        async def run_interrupt():
            entered = asyncio.Event()
            proceed = asyncio.Event()
            call_count = 0

            async def interrupting_unload(base_url, model, key=None):
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    entered.set()
                    await proceed.wait()
                    raise model_management.InterruptProcessingException()
                return "Ollama unloaded the model."

            with (
                mock.patch.dict("sys.modules", {"server": self._server_mod}),
                mock.patch.object(story_vram, "RELEASE_WAIT_POLL_SECONDS", 0.01),
                mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
                mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
                mock.patch.object(story_vram, "unload", side_effect=interrupting_unload),
            ):
                gate_task = asyncio.create_task(story_vram.release_for_gate(rel_id))
                await entered.wait()
                waiter_task = asyncio.create_task(story_vram._perform_release("waiter", interruptible=False))
                await asyncio.sleep(0.02)
                proceed.set()
                with self.assertRaises(model_management.InterruptProcessingException):
                    await gate_task
                waiter_result = await asyncio.wait_for(waiter_task, timeout=1.0)
            return waiter_result

        waiter_result = asyncio.run(run_interrupt())
        self.assertTrue(waiter_result)
        self.assertFalse(story_vram.is_releasing())
        self.assertIn("gate-int", self.server.prompt_queue.deleted_history)
        self.assertIn("int-target", self.server.prompt_queue.deleted_queue)
        self.assertEqual([row[1] for row in self.server.prompt_queue.waiting], [])

    def test_release_for_gate_interrupt_during_target_wait_attempts_cancel_and_logs_safely(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")

        # 1. Target has not entered queue yet during TARGET_APPEAR_GRACE_SECONDS -> attempts cancel_prompt, logs warning, re-raises
        rel_missing = self._register_gate(target_id="late-target", gate_id="gate-late")
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "TARGET_APPEAR_GRACE_SECONDS", 1.0),
            mock.patch.object(story_vram, "TARGET_POLL_SECONDS", 0.01),
            mock.patch.object(
                story_vram,
                "_throw_if_interrupted",
                side_effect=model_management.InterruptProcessingException(),
            ),
            mock.patch.object(story_vram.interrupt, "cancel_prompt", wraps=story_vram.interrupt.cancel_prompt) as cancel_spy,
            self.assertLogs(story_vram._log, level="WARNING") as logs,
        ):
            with self.assertRaises(model_management.InterruptProcessingException):
                asyncio.run(story_vram.release_for_gate(rel_missing))
        cancel_spy.assert_called_once_with(self.server.prompt_queue, "late-target")
        self.assertTrue(any("before target prompt late-target entered the queue" in line for line in logs.output))
        self.assertIn("gate-late", self.server.prompt_queue.deleted_history)

        # 2. Target enters queue right as interrupt fires -> cancel_prompt removes it cleanly
        rel_raced = self._register_gate(target_id="raced-target", gate_id="gate-raced")

        def interrupt_and_enqueue():
            self.server.prompt_queue.waiting.append((6, "raced-target", _gpu_prompt(), {}, ["2"], {}))
            raise model_management.InterruptProcessingException()

        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "TARGET_APPEAR_GRACE_SECONDS", 1.0),
            mock.patch.object(story_vram, "TARGET_POLL_SECONDS", 0.01),
            mock.patch.object(story_vram, "_throw_if_interrupted", side_effect=interrupt_and_enqueue),
        ):
            with self.assertRaises(model_management.InterruptProcessingException):
                asyncio.run(story_vram.release_for_gate(rel_raced))
        self.assertIn("raced-target", self.server.prompt_queue.deleted_queue)
        self.assertEqual([row[1] for row in self.server.prompt_queue.waiting], [])

        # 3. Unexpected exception inside cancel_prompt is logged without crashing or masking InterruptProcessingException
        rel_err = self._register_gate(target_id="err-target", gate_id="gate-err-cancel")
        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "TARGET_APPEAR_GRACE_SECONDS", 1.0),
            mock.patch.object(
                story_vram,
                "_throw_if_interrupted",
                side_effect=model_management.InterruptProcessingException(),
            ),
            mock.patch.object(story_vram.interrupt, "cancel_prompt", side_effect=RuntimeError("queue mutex broken")),
            self.assertLogs(story_vram._log, level="WARNING") as logs_err,
        ):
            with self.assertRaises(model_management.InterruptProcessingException):
                asyncio.run(story_vram.release_for_gate(rel_err))
        self.assertTrue(any("failed to cancel target prompt err-target" in line for line in logs_err.output))

    def test_release_for_gate_interrupt_during_ai_idle_cancels_target_and_aborts_fast_handle(self):
        res = story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        comfy_idle = types.SimpleNamespace(busy=lambda: False)
        handle = story_vram.try_enter_fast_local_ai(res, comfy_idle)
        self.assertIsInstance(handle, story_vram.FastLocalAIHandle)

        self.server.prompt_queue.waiting.append((5, "gpu-target", _gpu_prompt(), {}, ["2"], {}))
        rel_id = self._register_gate(target_id="gpu-target", gate_id="gate-ai-idle")

        async def run_scenario():
            started = asyncio.Event()
            stream_cancelled = False

            async def slow_stream():
                nonlocal stream_cancelled
                started.set()
                try:
                    await asyncio.sleep(10.0)
                except asyncio.CancelledError:
                    stream_cancelled = True
                    raise

            interrupted = {"flag": False}

            def check_interrupt():
                if interrupted["flag"]:
                    raise model_management.InterruptProcessingException()

            with (
                mock.patch.dict("sys.modules", {"server": self._server_mod}),
                mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
                mock.patch.object(story_vram, "TURN_INTERRUPT_POLL_SECONDS", 0.01),
                mock.patch.object(story_vram, "_throw_if_interrupted", side_effect=check_interrupt),
            ):
                ai_task = asyncio.create_task(story_vram.run_with_turn(handle, slow_stream(), poll_seconds=0.01))
                await started.wait()
                gate_task = asyncio.create_task(story_vram.release_for_gate(rel_id))
                await asyncio.sleep(0.03)
                # Before interrupt, fast-path handle must NOT be signalled
                self.assertFalse(handle.interrupted.is_set())
                self.assertFalse(ai_task.done())

                interrupted["flag"] = True
                with self.assertRaises(model_management.InterruptProcessingException):
                    await asyncio.wait_for(gate_task, timeout=1.0)
                with self.assertRaises(story_vram.TurnInterruptedError):
                    await asyncio.wait_for(ai_task, timeout=1.0)
            return stream_cancelled

        stream_cancelled = asyncio.run(run_scenario())
        self.assertTrue(stream_cancelled)
        self.assertTrue(handle.interrupted.is_set())
        self.assertIn("gpu-target", self.server.prompt_queue.deleted_queue)
        self.assertEqual([row[1] for row in self.server.prompt_queue.waiting], [])
        self.assertIn("gate-ai-idle", self.server.prompt_queue.deleted_history)

        story_vram.exit_active_local_ai(handle)
        self.assertEqual(story_vram._FAST_AI_HANDLES, set())
        self.assertTrue(story_vram._AI_IDLE.is_set())

    def test_release_for_gate_interrupt_flag_during_non_raising_unload_cancels_target(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        self.server.prompt_queue.waiting.append((5, "unload-target", _gpu_prompt(), {}, ["2"], {}))
        rel_id = self._register_gate(target_id="unload-target", gate_id="gate-unload-flag")

        interrupted = {"flag": False}

        def check_interrupt():
            if interrupted["flag"]:
                raise model_management.InterruptProcessingException()

        async def non_raising_unload(base_url, model, key=None):
            interrupted["flag"] = True
            return "Ollama unloaded the model."

        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "_throw_if_interrupted", side_effect=check_interrupt),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload", side_effect=non_raising_unload),
        ):
            with self.assertRaises(model_management.InterruptProcessingException):
                asyncio.run(story_vram.release_for_gate(rel_id))

        self.assertFalse(story_vram.is_releasing())
        self.assertIn("unload-target", self.server.prompt_queue.deleted_queue)
        self.assertEqual([row[1] for row in self.server.prompt_queue.waiting], [])
        self.assertIn("gate-unload-flag", self.server.prompt_queue.deleted_history)

    def test_release_for_gate_interrupt_flag_during_server_unloaded_or_early_exit_cancels_target(self):
        # 1. Interrupt flag set during non-raising is_server_loaded() -> False
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        self.server.prompt_queue.waiting.append((5, "status-target", _gpu_prompt(), {}, ["2"], {}))
        rel_status = self._register_gate(target_id="status-target", gate_id="gate-status-flag")

        interrupted = {"flag": False}

        def check_interrupt():
            if interrupted["flag"]:
                raise model_management.InterruptProcessingException()

        async def non_raising_is_loaded(resident):
            interrupted["flag"] = True
            return False

        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(story_vram, "_throw_if_interrupted", side_effect=check_interrupt),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
            mock.patch.object(story_vram, "is_server_loaded", side_effect=non_raising_is_loaded),
        ):
            with self.assertRaises(model_management.InterruptProcessingException):
                asyncio.run(story_vram.release_for_gate(rel_status))

        self.assertFalse(story_vram.is_releasing())
        self.assertIn("status-target", self.server.prompt_queue.deleted_queue)
        self.assertEqual([row[1] for row in self.server.prompt_queue.waiting], [])
        self.assertIn("gate-status-flag", self.server.prompt_queue.deleted_history)

        # 2. Interrupt flag already set before early return (no resident / should_unload=False)
        self.server.prompt_queue.waiting.append((6, "early-target", _gpu_prompt(), {}, ["2"], {}))
        rel_early = self._register_gate(target_id="early-target", gate_id="gate-early-flag")

        with (
            mock.patch.dict("sys.modules", {"server": self._server_mod}),
            mock.patch.object(
                story_vram,
                "_throw_if_interrupted",
                side_effect=model_management.InterruptProcessingException(),
            ),
        ):
            with self.assertRaises(model_management.InterruptProcessingException):
                asyncio.run(story_vram.release_for_gate(rel_early))

        self.assertIn("early-target", self.server.prompt_queue.deleted_queue)
        self.assertEqual([row[1] for row in self.server.prompt_queue.waiting], [])
        self.assertIn("gate-early-flag", self.server.prompt_queue.deleted_history)

    def test_release_if_needed_busy_guard_skips_aimdo_on_aiohttp(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        busy_comfy = types.SimpleNamespace(busy=lambda: True)
        unload_mock = mock.AsyncMock(return_value="Ollama unloaded the model.")

        with (
            mock.patch.object(vram_fit, "should_unload_local_llm") as fit_mock,
            mock.patch.object(vram_fit, "effective_free_vram") as free_mock,
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload", unload_mock),
        ):
            released = asyncio.run(story_vram.release_if_needed(_gpu_prompt(), force=False, comfy=busy_comfy))

        self.assertTrue(released)
        fit_mock.assert_not_called()
        free_mock.assert_not_called()
        unload_mock.assert_awaited_once()
        self.assertIsNone(story_vram.get_resident())

    def test_release_if_needed_busy_check_error_fails_closed_and_logs_warning(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        broken_comfy = types.SimpleNamespace(busy=mock.Mock(side_effect=RuntimeError("queue lock broken")))
        unload_status_mock = mock.AsyncMock(
            return_value=story_vram.UnloadResult(True, "Ollama unloaded the model.", "unloaded")
        )

        with (
            mock.patch.object(vram_fit, "should_unload_local_llm") as fit_mock,
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload_with_status", unload_status_mock),
            self.assertLogs(story_vram._log, level="WARNING") as logs,
        ):
            released = asyncio.run(story_vram.release_if_needed(_gpu_prompt(), force=False, comfy=broken_comfy))

        self.assertTrue(released)
        fit_mock.assert_not_called()
        unload_status_mock.assert_awaited_once()
        self.assertIsNone(story_vram.get_resident())
        self.assertTrue(any("busy check failed" in line.lower() for line in logs.output))

    def test_perform_release_keeps_resident_on_structured_unload_failure_and_exception(self):
        res = story_vram.mark_resident("http://localhost:11434/v1", "qwen3", key="sk-secret-999")

        # 1. unload_with_status returns unloaded=False -> keeps _RESIDENT, logs scrubbed warning, returns False
        fail_result = story_vram.UnloadResult(
            False, "Ollama kept the model loaded: bad token sk-secret-999.", "kept_loaded"
        )
        with (
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload_with_status", mock.AsyncMock(return_value=fail_result)),
            self.assertLogs(story_vram._log, level="WARNING") as logs,
        ):
            released = asyncio.run(story_vram._perform_release("tight vram", interruptible=False))

        self.assertFalse(released)
        self.assertEqual(story_vram.get_resident(), res)
        self.assertFalse(story_vram.is_releasing())
        self.assertTrue(any("sk-secret-999" not in line and "[key]" in line for line in logs.output))

        # 2. unload_with_status raises Exception -> keeps _RESIDENT, logs scrubbed warning, returns False
        with (
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(
                story_vram, "unload_with_status", mock.AsyncMock(side_effect=RuntimeError("boom sk-secret-999"))
            ),
            self.assertLogs(story_vram._log, level="WARNING") as logs2,
        ):
            released2 = asyncio.run(story_vram._perform_release("tight vram", interruptible=False))

        self.assertFalse(released2)
        self.assertEqual(story_vram.get_resident(), res)
        self.assertFalse(story_vram.is_releasing())
        self.assertTrue(any("sk-secret-999" not in line and "[key]" in line for line in logs2.output))


class TestUnloadWithStatusAndHookLogging(unittest.TestCase):
    def setUp(self):
        _reset_story_vram()

    def tearDown(self):
        _reset_story_vram()

    def _run_unload_status(self, routes, *, model="qwen3:8b", key=None):
        session = _FakeSession(routes)
        with mock.patch.object(aiohttp, "ClientSession", return_value=session):
            return asyncio.run(story_vram.unload_with_status("http://localhost:8000/v1", model, key=key))

    def test_unload_with_status_structured_failures_and_successes(self):
        # 1. Timeout
        res_timeout = self._run_unload_status({"/api/health": TimeoutError("timed out")})
        self.assertFalse(res_timeout.unloaded)
        self.assertEqual(res_timeout.reason, "timeout")
        self.assertIn("didn't answer", res_timeout.message)

        # 2. Redirect (302)
        res_redir = self._run_unload_status({"/api/health": (302, {})})
        self.assertFalse(res_redir.unloaded)
        self.assertEqual(res_redir.reason, "redirect")
        self.assertIn("redirected", res_redir.message)

        # 3. HTTP 401 / 403 refusal
        res_401 = self._run_unload_status({"/api/health": (401, {"error": "unauthorized"})})
        self.assertFalse(res_401.unloaded)
        self.assertEqual(res_401.reason, "auth_refused")
        self.assertIn("refused the key", res_401.message)

        res_403 = self._run_unload_status({"/api/v1/models": (403, {"error": "forbidden"})})
        self.assertFalse(res_403.unloaded)
        self.assertEqual(res_403.reason, "auth_refused")

        # 4. Server kept-loaded (Ollama 500, LM Studio 500, Unsloth still active, Strata unconfirmed)
        res_ollama_err = self._run_unload_status(
            {
                "/api/version": (200, {"version": "0.6.0"}),
                "/api/chat": (500, {"error": "busy sk-secret-1"}),
            },
            key="sk-secret-1",
        )
        self.assertFalse(res_ollama_err.unloaded)
        self.assertEqual(res_ollama_err.reason, "kept_loaded")
        self.assertNotIn("sk-secret-1", res_ollama_err.message)
        self.assertIn("[key]", res_ollama_err.message)

        res_lms_err = self._run_unload_status(
            {
                "/api/v1/models": (200, {"models": [{"key": "qwen3:8b", "loaded_instances": [{"id": "i1"}]}]}),
                "/api/v1/models/unload": (500, {"error": "busy"}),
            }
        )
        self.assertFalse(res_lms_err.unloaded)
        self.assertEqual(res_lms_err.reason, "kept_loaded")

        res_unsloth_kept = self._run_unload_status(
            {
                "/api/health": (200, {"service": "Unsloth UI Backend"}),
                "/v1/status": (200, {"active_model": "Qwen3", "model_identifier": "unsloth/qwen3"}),
                "/v1/unload": (200, {"ok": True}),
            }
        )
        self.assertFalse(res_unsloth_kept.unloaded)
        self.assertEqual(res_unsloth_kept.reason, "kept_loaded")

        res_strata_unconfirmed = self._run_unload_status(
            {
                "/api/health": (200, {"service": "strata"}),
                "/v1/status": (200, {"loaded": True, "model": "qwen3"}),
                "/v1/unload": (200, {"ok": True}),
            }
        )
        self.assertFalse(res_strata_unconfirmed.unloaded)
        self.assertEqual(res_strata_unconfirmed.reason, "unconfirmed")

        # 5. Unknown server
        res_unknown = self._run_unload_status({})
        self.assertFalse(res_unknown.unloaded)
        self.assertEqual(res_unknown.reason, "unknown_server")

        # 6. Success & unload() wrapper returns message str
        routes_ok = {
            "/api/version": (200, {"version": "0.6.0"}),
            "/api/chat": (200, {"done": True}),
        }
        res_ok = self._run_unload_status(routes_ok)
        self.assertTrue(res_ok.unloaded)
        self.assertEqual(res_ok.reason, "unloaded")
        session_ok = _FakeSession(routes_ok)
        with mock.patch.object(aiohttp, "ClientSession", return_value=session_ok):
            msg = asyncio.run(story_vram.unload("http://localhost:8000/v1", "qwen3:8b"))
        self.assertIsInstance(msg, str)
        self.assertEqual(msg, res_ok.message)

    def test_gate_and_prompt_hook_log_warnings_on_lookup_failures(self):
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        server = _FakeServer(number=5)

        # 1. nodes import failure in enqueue_release_gate_if_needed -> logs WARNING, returns None
        with (
            mock.patch.dict("sys.modules", {"nodes": None}),
            self.assertLogs(story_vram._log, level="WARNING") as logs_nodes,
        ):
            out = story_vram.enqueue_release_gate_if_needed(server, str(uuid.uuid4()), _gpu_prompt())
        self.assertIsNone(out)
        self.assertTrue(any("registration" in line.lower() for line in logs_nodes.output))

        # 2. PromptServer.instance failure in on_prompt_handler -> logs WARNING, returns payload unchanged
        body = {"prompt": _gpu_prompt()}
        with (
            mock.patch.dict("sys.modules", {"server": None}),
            self.assertLogs(story_vram._log, level="WARNING") as logs_srv,
        ):
            res_body = story_vram.on_prompt_handler(body)
        self.assertIs(res_body, body)
        self.assertTrue(any("promptserver" in line.lower() for line in logs_srv.output))

        # 3. native_queue._internal_validation failure -> logs WARNING and still proceeds
        broken_var = types.SimpleNamespace(get=mock.Mock(side_effect=RuntimeError("ctx err")))
        with (
            mock.patch.object(native_queue, "_internal_validation", broken_var),
            mock.patch.dict("sys.modules", {"server": None}),
            self.assertLogs(story_vram._log, level="WARNING") as logs_nq,
        ):
            story_vram.on_prompt_handler({"prompt": _gpu_prompt()})
        self.assertTrue(any("internal validation" in line.lower() for line in logs_nq.output))


if __name__ == "__main__":
    unittest.main()
