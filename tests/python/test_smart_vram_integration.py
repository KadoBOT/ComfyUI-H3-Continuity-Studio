"""Integration tests for H3C_ReleaseLocalAI node, routes hook ordering, NativeQueue, and describe_continuity."""

import asyncio
from contextlib import asynccontextmanager
import io
import json
import threading
import types
import unittest
import uuid
from unittest import mock

from aiohttp import web
from PIL import Image

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import nodes  # noqa: E402

from h3_continuity import (  # noqa: E402
    routes,
    extension,
    image_descriptions,
    llm,
    story_backend,
    story_node,
    story_vram,
    story_writer,
    vram_fit,
)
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


def _png_bytes(rgb=(90, 80, 70)):
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), rgb).save(buf, format="PNG")
    return buf.getvalue()


class _FakeQueue:
    def __init__(self):
        self.running = []
        self.waiting = []
        self.history = {}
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
        self.history.pop(prompt_id, None)


class _FakePromptServer:
    def __init__(self, number=7):
        self.number = number
        self.routes = web.RouteTableDef()
        self.prompt_queue = _FakeQueue()
        self.handlers = []
        self.node_replace_manager = types.SimpleNamespace(apply_replacements=lambda graph: None)

    def add_on_prompt_handler(self, handler):
        self.handlers.append(handler)

    def trigger_on_prompt(self, json_data):
        data = json_data
        for handler in self.handlers:
            data = handler(data)
        return data


class TestSmartVramIntegration(unittest.TestCase):
    def setUp(self):
        _reset_story_vram()

    def tearDown(self):
        _reset_story_vram()

    def test_h3c_release_local_ai_node_schema_registration_and_execute(self):
        node_list = asyncio.run(extension.H3ContinuityExtension().get_node_list())
        self.assertIn(story_node.H3C_ReleaseLocalAI, node_list)

        schema = story_node.H3C_ReleaseLocalAI.define_schema()
        self.assertEqual(schema.node_id, story_vram.RELEASE)
        self.assertTrue(schema.is_output_node)
        self.assertTrue(schema.is_dev_only)
        input_ids = [inp.id for inp in schema.inputs]
        self.assertEqual(input_ids, ["release_id"])

        with mock.patch.object(story_vram, "release_for_gate", mock.AsyncMock()) as gate_mock:
            asyncio.run(story_node.H3C_ReleaseLocalAI.execute("rel-1"))
        gate_mock.assert_awaited_once_with("rel-1")

    def test_routes_register_installs_vram_hook_after_timeline_api_admission(self):
        server = _FakePromptServer(number=3)
        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = types.SimpleNamespace(instance=server)

        def fake_runtime(instance):
            native_queue.NativeQueue(instance)
            return types.SimpleNamespace(routes_registered=False)

        with (
            mock.patch.dict("sys.modules", {"server": fake_server_mod}),
            mock.patch.object(story_writer.WRITER_JOBS, "updated", story_writer.WRITER_JOBS.updated),
            mock.patch("h3_continuity.timeline_api.routes.runtime", side_effect=fake_runtime),
            mock.patch("h3_continuity.timeline_api.routes.register"),
            mock.patch("h3_continuity.agent_api.routes.register"),
        ):
            self.assertTrue(routes.register())

        self.assertIn(native_queue.admission, server.handlers)
        self.assertIn(story_vram.on_prompt_handler, server.handlers)
        self.assertGreater(
            server.handlers.index(story_vram.on_prompt_handler),
            server.handlers.index(native_queue.admission),
        )

        # When admission rejects a prompt by clearing prompt -> {}, on_prompt_handler queues 0 gates.
        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        fake_records = types.SimpleNamespace(owner_for_sequence=lambda name: "proj-1")
        graph = {
            "1": {"class_type": "H3C_Timeline", "inputs": {"name": "owned_seq"}},
        }
        with (
            mock.patch.dict("sys.modules", {"server": fake_server_mod}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch("h3_continuity.timeline_api.service._records_provider", lambda: fake_records),
        ):
            result = server.trigger_on_prompt({"prompt": graph})
        self.assertEqual(result["prompt"], {})
        self.assertEqual(server.prompt_queue.puts, [])

    def test_native_queue_validate_skips_gate_and_submit_enqueues_gate_before_put(self):
        server = _FakePromptServer(number=7)
        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = types.SimpleNamespace(instance=server)
        fake_execution = types.ModuleType("execution")
        fake_execution.SENSITIVE_EXTRA_DATA_KEYS = []

        async def fake_validate_prompt(prompt_id, prompt, partial_execution_targets=None):
            return (True, None, list(prompt.keys()), {})

        fake_execution.validate_prompt = fake_validate_prompt

        nq = native_queue.NativeQueue(server)
        story_vram.register_prompt_hook(server)

        gpu_graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors"}},
            "2": {"class_type": "KSampler", "inputs": {"model": ["1", 0]}},
        }
        pid = str(uuid.uuid4())
        meta = {"project_id": "p1"}

        story_vram.mark_resident("http://localhost:11434/v1", "qwen3")
        tight_est = vram_fit.PromptVramEstimate(True, False, 10 * vram_fit.GIB, False, "image")
        with (
            mock.patch.dict("sys.modules", {"server": fake_server_mod, "execution": fake_execution}),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
            mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=tight_est),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
        ):
            validated = asyncio.run(nq.validate(gpu_graph, pid, meta))
            self.assertEqual(server.prompt_queue.puts, [])

            submitted = asyncio.run(nq.submit(validated))
            self.assertEqual(submitted["prompt_id"], pid)
            self.assertEqual(submitted["number"], 7)
            self.assertEqual(len(server.prompt_queue.puts), 2)
            gate_row, target_row = server.prompt_queue.puts
            self.assertEqual(gate_row[0], 6.5)
            self.assertEqual(gate_row[2]["h3c_release"]["class_type"], story_vram.RELEASE)
            self.assertEqual(target_row[0], 7)
            self.assertEqual(target_row[1], pid)

            # With no resident / active AI: submit() queues only the target prompt.
            _reset_story_vram()
            server.prompt_queue.puts.clear()
            server.prompt_queue.waiting.clear()
            pid2 = str(uuid.uuid4())
            validated2 = asyncio.run(nq.validate(gpu_graph, pid2, meta))
            asyncio.run(nq.submit(validated2))
            self.assertEqual(len(server.prompt_queue.puts), 1)
            self.assertEqual(server.prompt_queue.puts[0][1], pid2)

    def test_describe_continuity_switches_local_candidate_and_releases_before_local_vl_fallback(self):
        # Review Focus #5:
        # Candidate #1 (localhost, model-a) fails with ChatError(reached=True) -> marks model-a resident, exits active_local_ai.
        # Candidate #2 (localhost, model-b) calls release_if_needed(force=True) BEFORE llm.complete(), then fails (reached=True).
        # Fallback to _run_local_textgen_vl calls release_if_needed(synthetic_vl_prompt) AFTER active_local_ai exited
        # (zero _AI_IDLE deadlock) and BEFORE _run_local_textgen_vl executes.
        wf = {
            "timeline_node": "1",
            "api": {
                "1": {"class_type": "H3C_Timeline", "inputs": {"story": ["2", 0]}},
                "2": {
                    "class_type": "H3C_Story",
                    "inputs": {
                        "base_url": "http://127.0.0.1:1234/v1",
                        "model": "model-b",
                        "vision_base_url": "http://127.0.0.1:1234/v1",
                        "vision_model": "model-a",
                        "pictures": True,
                        "free_vram": True,
                        "thinking": "off",
                    },
                },
            },
        }
        png = _png_bytes()
        events = []

        @asynccontextmanager
        async def fake_gpu_turn(candidates, free_vram):
            yield True

        async def fake_complete(url, model, messages, **kwargs):
            events.append(("complete", model, story_vram.has_active_local_ai()))
            raise llm.ChatError(f"{model} failed after load", reached=True)

        real_release = story_vram.release_if_needed

        async def spy_release(prompt_dict=None, **kwargs):
            events.append((
                "release",
                kwargs.get("force", False),
                story_vram.get_resident().model if story_vram.get_resident() else None,
                story_vram._AI_IDLE.is_set(),
                isinstance(prompt_dict, dict) and "vl_clip" in prompt_dict,
            ))
            return await real_release(prompt_dict, **kwargs)

        async def fake_unload(base_url, model, key=None):
            events.append(("unload", model))
            return "Unloaded."

        def fake_local_vl(model_name, png_list, sys_prompt, user_prompt):
            events.append(("local_vl", model_name, story_vram.get_resident()))
            return json.dumps({
                "continuity_facts": "Fallback VL description of subject.",
                "conflicting_phrases": [],
            })

        with (
            mock.patch.object(image_descriptions, "has_vision", mock.AsyncMock(return_value=True)),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(image_descriptions, "gpu_turn", side_effect=fake_gpu_turn),
            mock.patch.object(image_descriptions.llm, "complete", side_effect=fake_complete),
            mock.patch.object(image_descriptions, "_run_local_textgen_vl", side_effect=fake_local_vl),
            mock.patch.object(story_vram, "release_if_needed", side_effect=spy_release),
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload", side_effect=fake_unload),
            mock.patch.object(story_vram, "on_this_pc", return_value=True),
            mock.patch.object(story_vram, "Comfy", side_effect=ImportError),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
        ):
            out = asyncio.run(
                asyncio.wait_for(
                    image_descriptions.describe_continuity(
                        [{"kind": "video_frame", "scope": "full"}],
                        None,
                        wf,
                        state={},
                        extract_fn=lambda s, f: png,
                    ),
                    timeout=2.0,
                )
            )

        self.assertIn("Fallback VL description", out["facts"])
        self.assertIsNone(story_vram.get_resident())
        self.assertFalse(story_vram.has_active_local_ai())
        self.assertEqual(
            events,
            [
                ("complete", "model-a", True),
                ("release", True, "model-a", True, False),
                ("unload", "model-a"),
                ("complete", "model-b", True),
                ("release", False, "model-b", True, True),
                ("unload", "model-b"),
                ("local_vl", "qwen3.5_9b.safetensors", None),
            ],
        )

    def test_local_vl_fallback_holds_story_turn_until_finally_cleanup_finishes(self):
        import comfy.model_management

        wf = {"timeline_node": "1", "api": {"1": {"class_type": "H3C_Timeline", "inputs": {}}}}
        png = _png_bytes()
        events = []

        class _WorkerComfy:
            def __init__(self):
                self.running = []
                self.waiting = []
                self.cancelled = []
                self._busy_checked = False
                self._next_id = 0

            def busy(self):
                self._busy_checked = True
                return bool(self.running or self.waiting)

            async def queue(self, prompt, outputs=None, front=False):
                self._next_id += 1
                pid = f"turn-{self._next_id}"
                self.waiting.append((self._next_id, pid, prompt))
                events.append(("queue_turn", pid))
                # Queue a user render right after H3C_StoryTurn enters the queue (TOCTOU window after busy()==False).
                self.waiting.append((self._next_id + 1, "render-1", {"1": {"class_type": "KSampler", "inputs": {}}}))
                events.append(("queue_render", "render-1"))
                return pid

            def ahead(self, prompt_id):
                if any(item[1] == prompt_id for item in self.running):
                    return 0
                for idx, item in enumerate(self.waiting):
                    if item[1] == prompt_id:
                        return len(self.running) + idx
                return None

            def cancel(self, prompt_id):
                self.cancelled.append(prompt_id)
                self.waiting = [item for item in self.waiting if item[1] != prompt_id]

        comfy_client = _WorkerComfy()
        story_vram.mark_resident("http://127.0.0.1:1234/v1", "resident-llm")

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("vl_load", clip_name))
                return ("FAKE_CLIP",)

        class FakeTextGen:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("vl_exec_start",))
                # Yield CPU time so the worker loop would start render-1 if H3C_StoryTurn weren't held.
                import time
                time.sleep(0.06)
                events.append(("vl_exec_end",))
                return ('{"continuity_facts": "Guarded local VL fact.", "conflicting_phrases": []}', "")

        def tracked_unload():
            events.append(("unload_all_models",))

        def tracked_cache():
            events.append(("soft_empty_cache",))

        def tracked_ephemeral():
            events.append(("cleanup_ephemeral",))

        async def run_scenario():
            worker_done = asyncio.Event()

            async def prompt_worker():
                while len(events) < 20:
                    if comfy_client.waiting:
                        item = comfy_client.waiting.pop(0)
                        comfy_client.running.append(item)
                        _, pid, prompt = item
                        try:
                            if "h3c_turn" in prompt:
                                write_id = prompt["h3c_turn"]["inputs"]["write"]
                                events.append(("hold_start", pid))
                                await story_vram.hold(write_id)
                                events.append(("hold_end", pid))
                            else:
                                events.append(("render_start", pid))
                                worker_done.set()
                                return
                        finally:
                            comfy_client.running.remove(item)
                    else:
                        await asyncio.sleep(0.005)

            worker_task = asyncio.create_task(prompt_worker())
            try:
                out = await asyncio.wait_for(
                    image_descriptions.describe_continuity(
                        [{"kind": "video_frame", "scope": "full"}],
                        None,
                        wf,
                        state={},
                        extract_fn=lambda s, f: png,
                        local_turn_timeout=1.0,
                    ),
                    timeout=2.0,
                )
                await asyncio.wait_for(worker_done.wait(), timeout=1.0)
            finally:
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass
            return out

        async def fake_unload_llm(base_url, model, key=None):
            events.append(("release_resident_llm", model))
            return "Unloaded."

        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(story_vram, "Comfy", return_value=comfy_client),
            mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
            mock.patch.object(story_vram, "unload", side_effect=fake_unload_llm),
            mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGen}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=tracked_unload),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=tracked_cache),
            mock.patch.object(comfy.model_management, "cleanup_ephemeral_models", side_effect=tracked_ephemeral, create=True),
            mock.patch.object(comfy.model_management, "throw_exception_if_processing_interrupted", lambda: None),
        ):
            out = asyncio.run(run_scenario())

        self.assertEqual(out["facts"], "Guarded local VL fact.")
        self.assertEqual(story_vram.TURNS, {})
        self.assertIsNone(story_vram.get_resident())
        # Verify strict ordering: release resident LLM -> queue turn -> hold_start -> VL exec -> VL finally cleanup -> hold_end -> render_start
        idx_release = events.index(("release_resident_llm", "resident-llm"))
        idx_queue_turn = events.index(("queue_turn", "turn-1"))
        idx_hold_start = events.index(("hold_start", "turn-1"))
        idx_vl_load = events.index(("vl_load", "qwen3.5_9b.safetensors"))
        idx_vl_end = events.index(("vl_exec_end",))
        idx_ephemeral = events.index(("cleanup_ephemeral",))
        idx_hold_end = events.index(("hold_end", "turn-1"))
        idx_render_start = events.index(("render_start", "render-1"))
        self.assertLess(idx_release, idx_queue_turn)
        self.assertLess(idx_queue_turn, idx_hold_start)
        self.assertLess(idx_hold_start, idx_vl_load)
        self.assertLess(idx_vl_load, idx_vl_end)
        self.assertLess(idx_vl_end, idx_ephemeral)
        self.assertLess(idx_ephemeral, idx_hold_end)
        self.assertLess(idx_hold_end, idx_render_start)

    def test_local_vl_fallback_cancels_turn_and_skips_on_timeout_or_dropped_turn(self):
        wf = {"timeline_node": "1", "api": {"1": {"class_type": "H3C_Timeline", "inputs": {}}}}
        png = _png_bytes()

        class _DelayedComfy:
            def __init__(self, *, drop_turn=False):
                self.drop_turn = drop_turn
                self.queued = []
                self.cancelled = []

            def busy(self):
                return False

            async def queue(self, prompt, outputs=None, front=False):
                pid = f"pending-turn-{len(self.queued) + 1}"
                self.queued.append(pid)
                return pid

            def ahead(self, prompt_id):
                return None if self.drop_turn else 1

            def cancel(self, prompt_id):
                self.cancelled.append(prompt_id)

        # Case 1: H3C_StoryTurn delayed beyond wait timeout -> cancels turn, skips local VL, returns empty promptly
        delayed_comfy = _DelayedComfy(drop_turn=False)
        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(image_descriptions, "_run_local_textgen_vl") as local_vl_mock,
            mock.patch.object(story_vram, "Comfy", return_value=delayed_comfy),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            self.assertLogs(image_descriptions._log, level="WARNING") as logs,
        ):
            out = asyncio.run(
                asyncio.wait_for(
                    image_descriptions.describe_continuity(
                        [{"kind": "video_frame", "scope": "full"}],
                        None,
                        wf,
                        state={},
                        extract_fn=lambda s, f: png,
                        local_turn_timeout=0.05,
                    ),
                    timeout=1.0,
                )
            )
        self.assertEqual(out, {"facts": "", "conflicting_phrases": []})
        local_vl_mock.assert_not_called()
        self.assertEqual(delayed_comfy.cancelled, ["pending-turn-1"])
        self.assertEqual(story_vram.TURNS, {})
        self.assertTrue(any("timed out" in msg for msg in logs.output))

        # Case 2: ComfyUI drops/interrupts H3C_StoryTurn -> skips local VL, cleans up turn, logs warning
        dropped_comfy = _DelayedComfy(drop_turn=True)
        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(image_descriptions, "_run_local_textgen_vl") as local_vl_mock,
            mock.patch.object(story_vram, "Comfy", return_value=dropped_comfy),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            self.assertLogs(image_descriptions._log, level="WARNING") as logs,
        ):
            out = asyncio.run(
                asyncio.wait_for(
                    image_descriptions.describe_continuity(
                        [{"kind": "video_frame", "scope": "full"}],
                        None,
                        wf,
                        state={},
                        extract_fn=lambda s, f: png,
                        local_turn_timeout=0.5,
                    ),
                    timeout=1.0,
                )
            )
        self.assertEqual(out, {"facts": "", "conflicting_phrases": []})
        local_vl_mock.assert_not_called()
        self.assertEqual(story_vram.TURNS, {})
        self.assertTrue(any("H3C_StoryTurn unavailable" in msg for msg in logs.output))

    def test_local_vl_fallback_cancellation_holds_story_turn_until_finally_cleanup_finishes(self):
        import comfy.model_management

        wf = {"timeline_node": "1", "api": {"1": {"class_type": "H3C_Timeline", "inputs": {}}}}
        png = _png_bytes()
        events = []
        vl_started = threading.Event()
        allow_vl_finish = threading.Event()

        class _WorkerComfy:
            def __init__(self):
                self.running = []
                self.waiting = []
                self._next_id = 0

            def busy(self):
                return bool(self.running or self.waiting)

            async def queue(self, prompt, outputs=None, front=False):
                self._next_id += 1
                pid = f"turn-{self._next_id}"
                self.waiting.append((self._next_id, pid, prompt))
                events.append(("queue_turn", pid))
                self.waiting.append((self._next_id + 1, "render-1", {"1": {"class_type": "KSampler", "inputs": {}}}))
                events.append(("queue_render", "render-1"))
                return pid

            def ahead(self, prompt_id):
                if any(item[1] == prompt_id for item in self.running):
                    return 0
                for idx, item in enumerate(self.waiting):
                    if item[1] == prompt_id:
                        return len(self.running) + idx
                return None

            def cancel(self, prompt_id):
                self.waiting = [item for item in self.waiting if item[1] != prompt_id]

        comfy_client = _WorkerComfy()

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("vl_load", clip_name))
                return ("FAKE_CLIP",)

        class FakeTextGen:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("vl_exec_start",))
                vl_started.set()
                allow_vl_finish.wait(timeout=2.0)
                events.append(("vl_exec_end",))
                return ('{"continuity_facts": "Cancelled mid-run.", "conflicting_phrases": []}', "")

        def tracked_unload():
            events.append(("unload_all_models",))

        def tracked_cache():
            events.append(("soft_empty_cache",))

        def tracked_ephemeral():
            events.append(("cleanup_ephemeral",))

        async def run_scenario():
            worker_done = asyncio.Event()

            async def prompt_worker():
                while True:
                    if comfy_client.waiting:
                        item = comfy_client.waiting.pop(0)
                        comfy_client.running.append(item)
                        _, pid, prompt = item
                        try:
                            if "h3c_turn" in prompt:
                                write_id = prompt["h3c_turn"]["inputs"]["write"]
                                events.append(("hold_start", pid))
                                await story_vram.hold(write_id)
                                events.append(("hold_end", pid))
                            else:
                                events.append(("render_start", pid))
                                worker_done.set()
                                return
                        finally:
                            comfy_client.running.remove(item)
                    else:
                        await asyncio.sleep(0.005)

            worker_task = asyncio.create_task(prompt_worker())
            describe_task = asyncio.create_task(
                image_descriptions.describe_continuity(
                    [{"kind": "video_frame", "scope": "full"}],
                    None,
                    wf,
                    state={},
                    extract_fn=lambda s, f: png,
                    local_turn_timeout=1.0,
                )
            )
            try:
                self.assertTrue(await asyncio.to_thread(vl_started.wait, 2.0))
                events.append(("cancel_requested",))
                describe_task.cancel()
                # Even after cancellation (and a repeated cancel), H3C_StoryTurn must stay held
                # until the worker thread finishes inference and its finally VRAM cleanup.
                await asyncio.sleep(0.05)
                self.assertFalse(describe_task.done())
                self.assertNotIn(("hold_end", "turn-1"), events)
                self.assertNotIn(("render_start", "render-1"), events)
                self.assertTrue(bool(story_vram.TURNS))

                describe_task.cancel()
                await asyncio.sleep(0.02)
                self.assertFalse(describe_task.done())
                self.assertNotIn(("hold_end", "turn-1"), events)

                allow_vl_finish.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(describe_task, timeout=2.0)
                await asyncio.wait_for(worker_done.wait(), timeout=1.0)
            finally:
                allow_vl_finish.set()
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass

        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(story_vram, "Comfy", return_value=comfy_client),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGen}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=tracked_unload),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=tracked_cache),
            mock.patch.object(comfy.model_management, "cleanup_ephemeral_models", side_effect=tracked_ephemeral, create=True),
            mock.patch.object(comfy.model_management, "throw_exception_if_processing_interrupted", lambda: None),
        ):
            asyncio.run(run_scenario())

        self.assertEqual(story_vram.TURNS, {})
        idx_hold_start = events.index(("hold_start", "turn-1"))
        idx_vl_start = events.index(("vl_exec_start",))
        idx_cancel = events.index(("cancel_requested",))
        idx_vl_end = events.index(("vl_exec_end",))
        idx_unload = events.index(("unload_all_models",), idx_vl_end)
        idx_cache = events.index(("soft_empty_cache",), idx_unload)
        idx_ephemeral = events.index(("cleanup_ephemeral",), idx_cache)
        idx_hold_end = events.index(("hold_end", "turn-1"))
        idx_render_start = events.index(("render_start", "render-1"))
        self.assertLess(idx_hold_start, idx_vl_start)
        self.assertLess(idx_vl_start, idx_cancel)
        self.assertLess(idx_cancel, idx_vl_end)
        self.assertLess(idx_vl_end, idx_unload)
        self.assertLess(idx_unload, idx_cache)
        self.assertLess(idx_cache, idx_ephemeral)
        self.assertLess(idx_ephemeral, idx_hold_end)
        self.assertLess(idx_hold_end, idx_render_start)

    def test_comfy_interrupt_during_local_vl_holds_prompt_worker_until_cleanup_finishes(self):
        import comfy.model_management

        wf = {"timeline_node": "1", "api": {"1": {"class_type": "H3C_Timeline", "inputs": {}}}}
        png = _png_bytes()
        events = []
        vl_started = threading.Event()
        allow_vl_finish = threading.Event()
        interrupted = {"flag": False}

        class _InterruptExc(Exception):
            pass

        class _WorkerComfy:
            def __init__(self):
                self.running = []
                self.waiting = []
                self._next_id = 0

            def busy(self):
                return bool(self.running or self.waiting)

            async def queue(self, prompt, outputs=None, front=False):
                self._next_id += 1
                pid = f"turn-{self._next_id}"
                self.waiting.append((self._next_id, pid, prompt))
                events.append(("queue_turn", pid))
                self.waiting.append((self._next_id + 1, "render-1", {"1": {"class_type": "KSampler", "inputs": {}}}))
                events.append(("queue_render", "render-1"))
                return pid

            def ahead(self, prompt_id):
                if any(item[1] == prompt_id for item in self.running):
                    return 0
                for idx, item in enumerate(self.waiting):
                    if item[1] == prompt_id:
                        return len(self.running) + idx
                return None

            def cancel(self, prompt_id):
                self.waiting = [item for item in self.waiting if item[1] != prompt_id]

        comfy_client = _WorkerComfy()

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("vl_load", clip_name))
                return ("FAKE_CLIP",)

        class FakeTextGen:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("vl_exec_start",))
                vl_started.set()
                allow_vl_finish.wait(timeout=2.0)
                events.append(("vl_exec_end",))
                return ('{"continuity_facts": "Finished within grace.", "conflicting_phrases": []}', "")

        def check_interrupt():
            if interrupted["flag"]:
                raise _InterruptExc("interrupted")

        async def run_scenario():
            worker_done = asyncio.Event()

            async def prompt_worker():
                while True:
                    if comfy_client.waiting:
                        item = comfy_client.waiting.pop(0)
                        comfy_client.running.append(item)
                        _, pid, prompt = item
                        try:
                            if "h3c_turn" in prompt:
                                write_id = prompt["h3c_turn"]["inputs"]["write"]
                                events.append(("hold_start", pid))
                                try:
                                    await story_vram.hold(write_id)
                                    events.append(("hold_end", pid))
                                except _InterruptExc:
                                    events.append(("hold_interrupted", pid))
                            else:
                                events.append(("render_start", pid))
                                worker_done.set()
                                return
                        finally:
                            comfy_client.running.remove(item)
                    else:
                        await asyncio.sleep(0.005)

            worker_task = asyncio.create_task(prompt_worker())
            describe_task = asyncio.create_task(
                image_descriptions.describe_continuity(
                    [{"kind": "video_frame", "scope": "full"}],
                    None,
                    wf,
                    state={},
                    extract_fn=lambda s, f: png,
                    local_turn_timeout=1.0,
                )
            )
            try:
                self.assertTrue(await asyncio.to_thread(vl_started.wait, 2.0))
                events.append(("interrupt_requested",))
                interrupted["flag"] = True
                await asyncio.sleep(0.05)

                # prompt_worker must stay blocked in hold() until the active vision thread finishes cleanup.
                self.assertNotIn(("hold_interrupted", "turn-1"), events)
                self.assertNotIn(("render_start", "render-1"), events)
                active_turns = list(story_vram.TURNS.values())
                self.assertEqual(len(active_turns), 1)
                self.assertTrue(active_turns[0].interrupted.is_set())
                self.assertTrue(active_turns[0].in_process_gpu.is_set())
                self.assertTrue(active_turns[0].owns_gpu.is_set())

                allow_vl_finish.set()
                await asyncio.wait_for(describe_task, timeout=2.0)
                await asyncio.wait_for(worker_done.wait(), timeout=1.0)
                self.assertFalse(active_turns[0].owns_gpu.is_set())
            finally:
                allow_vl_finish.set()
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass

        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(story_vram, "IN_PROCESS_INTERRUPT_GRACE_SECONDS", 2.0),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(story_vram, "Comfy", return_value=comfy_client),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGen}),
            mock.patch.object(comfy.model_management, "InterruptProcessingException", _InterruptExc),
            mock.patch.object(comfy.model_management, "throw_exception_if_processing_interrupted", side_effect=check_interrupt),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append(("unload_all_models",))),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append(("soft_empty_cache",))),
            mock.patch.object(comfy.model_management, "cleanup_ephemeral_models", side_effect=lambda: events.append(("cleanup_ephemeral",)), create=True),
        ):
            asyncio.run(run_scenario())

        self.assertEqual(story_vram.TURNS, {})
        idx_interrupt = events.index(("interrupt_requested",))
        idx_vl_end = events.index(("vl_exec_end",))
        idx_unload = events.index(("unload_all_models",), idx_vl_end)
        idx_cache = events.index(("soft_empty_cache",), idx_unload)
        idx_ephemeral = events.index(("cleanup_ephemeral",), idx_cache)
        idx_hold_interrupted = events.index(("hold_interrupted", "turn-1"))
        idx_render_start = events.index(("render_start", "render-1"))
        self.assertLess(idx_interrupt, idx_vl_end)
        self.assertLess(idx_vl_end, idx_unload)
        self.assertLess(idx_unload, idx_cache)
        self.assertLess(idx_cache, idx_ephemeral)
        self.assertLess(idx_ephemeral, idx_hold_interrupted)
        self.assertLess(idx_hold_interrupted, idx_render_start)

    def test_comfy_interrupt_grace_timeout_clears_ownership_and_skips_global_unload(self):
        import comfy.model_management

        wf = {"timeline_node": "1", "api": {"1": {"class_type": "H3C_Timeline", "inputs": {}}}}
        png = _png_bytes()
        events = []
        vl_started = threading.Event()
        allow_vl_finish = threading.Event()
        interrupted = {"flag": False}

        class _InterruptExc(Exception):
            pass

        class _FakePatcher:
            def detach(self):
                events.append(("patcher_detach",))

        class _FakeClip:
            def __init__(self):
                self.patcher = _FakePatcher()

        class _WorkerComfy:
            def __init__(self):
                self.running = []
                self.waiting = []
                self._next_id = 0

            def busy(self):
                return bool(self.running or self.waiting)

            async def queue(self, prompt, outputs=None, front=False):
                self._next_id += 1
                pid = f"turn-{self._next_id}"
                self.waiting.append((self._next_id, pid, prompt))
                self.waiting.append((self._next_id + 1, "render-1", {"1": {"class_type": "KSampler", "inputs": {}}}))
                return pid

            def ahead(self, prompt_id):
                if any(item[1] == prompt_id for item in self.running):
                    return 0
                for idx, item in enumerate(self.waiting):
                    if item[1] == prompt_id:
                        return len(self.running) + idx
                return None

            def cancel(self, prompt_id):
                self.waiting = [item for item in self.waiting if item[1] != prompt_id]

        comfy_client = _WorkerComfy()

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("vl_load", clip_name))
                return (_FakeClip(),)

        class FakeTextGen:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("vl_exec_start",))
                vl_started.set()
                allow_vl_finish.wait(timeout=2.0)
                events.append(("vl_exec_end",))
                return ('{"continuity_facts": "Late exit after timeout.", "conflicting_phrases": []}', "")

        def check_interrupt():
            if interrupted["flag"]:
                raise _InterruptExc("interrupted")

        async def run_scenario():
            worker_done = asyncio.Event()

            async def prompt_worker():
                while True:
                    if comfy_client.waiting:
                        item = comfy_client.waiting.pop(0)
                        comfy_client.running.append(item)
                        _, pid, prompt = item
                        try:
                            if "h3c_turn" in prompt:
                                write_id = prompt["h3c_turn"]["inputs"]["write"]
                                try:
                                    await story_vram.hold(write_id)
                                except _InterruptExc:
                                    events.append(("hold_interrupted", pid))
                            else:
                                events.append(("render_start", pid))
                                worker_done.set()
                                return
                        finally:
                            comfy_client.running.remove(item)
                    else:
                        await asyncio.sleep(0.005)

            worker_task = asyncio.create_task(prompt_worker())
            describe_task = asyncio.create_task(
                image_descriptions.describe_continuity(
                    [{"kind": "video_frame", "scope": "full"}],
                    None,
                    wf,
                    state={},
                    extract_fn=lambda s, f: png,
                    local_turn_timeout=1.0,
                )
            )
            try:
                self.assertTrue(await asyncio.to_thread(vl_started.wait, 2.0))
                interrupted["flag"] = True
                # Grace timeout expires while TextGenerateV2 is still running -> prompt_worker starts render-1.
                await asyncio.wait_for(worker_done.wait(), timeout=1.0)
                self.assertIn(("hold_interrupted", "turn-1"), events)
                self.assertIn(("render_start", "render-1"), events)
                self.assertNotIn(("vl_exec_end",), events)

                allow_vl_finish.set()
                await asyncio.wait_for(describe_task, timeout=2.0)
            finally:
                allow_vl_finish.set()
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass

        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(story_vram, "IN_PROCESS_INTERRUPT_GRACE_SECONDS", 0.04),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(story_vram, "Comfy", return_value=comfy_client),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGen}),
            mock.patch.object(comfy.model_management, "InterruptProcessingException", _InterruptExc),
            mock.patch.object(comfy.model_management, "throw_exception_if_processing_interrupted", side_effect=check_interrupt),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append(("unload_all_models",))),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append(("soft_empty_cache",))),
            mock.patch.object(comfy.model_management, "cleanup_ephemeral_models", side_effect=lambda: events.append(("cleanup_ephemeral",)), create=True),
            self.assertLogs(image_descriptions._log, level="WARNING") as logs,
        ):
            asyncio.run(run_scenario())

        self.assertEqual(story_vram.TURNS, {})
        idx_render_start = events.index(("render_start", "render-1"))
        idx_vl_end = events.index(("vl_exec_end",))
        self.assertLess(idx_render_start, idx_vl_end)
        post_vl_events = events[idx_vl_end:]
        self.assertNotIn(("unload_all_models",), post_vl_events)
        self.assertNotIn(("soft_empty_cache",), post_vl_events)
        self.assertNotIn(("cleanup_ephemeral",), post_vl_events)
        self.assertIn(("patcher_detach",), post_vl_events)
        self.assertTrue(any("lost GPU ownership" in msg for msg in logs.output))

    def test_comfy_interrupt_before_local_vl_load_aborts_early(self):
        import comfy.model_management

        wf = {"timeline_node": "1", "api": {"1": {"class_type": "H3C_Timeline", "inputs": {}}}}
        png = _png_bytes()
        events = []
        interrupted = {"flag": False}
        interrupt_observed = threading.Event()

        class _InterruptExc(Exception):
            pass

        class _WorkerComfy:
            def __init__(self):
                self.running = []
                self.waiting = []
                self._next_id = 0

            def busy(self):
                return bool(self.running or self.waiting)

            async def queue(self, prompt, outputs=None, front=False):
                self._next_id += 1
                pid = f"turn-{self._next_id}"
                self.waiting.append((self._next_id, pid, prompt))
                self.waiting.append((self._next_id + 1, "render-1", {"1": {"class_type": "KSampler", "inputs": {}}}))
                return pid

            def ahead(self, prompt_id):
                if any(item[1] == prompt_id for item in self.running):
                    return 0
                for idx, item in enumerate(self.waiting):
                    if item[1] == prompt_id:
                        return len(self.running) + idx
                return None

            def cancel(self, prompt_id):
                self.waiting = [item for item in self.waiting if item[1] != prompt_id]

        comfy_client = _WorkerComfy()

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("vl_load", clip_name))
                return ("FAKE_CLIP",)

        class FakeTextGen:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("vl_exec_start",))
                return ('{"continuity_facts": "Should not run.", "conflicting_phrases": []}', "")

        def check_interrupt():
            if interrupted["flag"]:
                interrupt_observed.set()
                raise _InterruptExc("interrupted")

        real_to_tensors = image_descriptions._pngs_to_comfy_tensors

        def delayed_to_tensors(png_list):
            # Trigger interrupt right after turn is active and before CLIPLoader allocates GPU memory.
            interrupted["flag"] = True
            interrupt_observed.wait(timeout=1.0)
            return real_to_tensors(png_list)

        async def run_scenario():
            worker_done = asyncio.Event()

            async def prompt_worker():
                while True:
                    if comfy_client.waiting:
                        item = comfy_client.waiting.pop(0)
                        comfy_client.running.append(item)
                        _, pid, prompt = item
                        try:
                            if "h3c_turn" in prompt:
                                write_id = prompt["h3c_turn"]["inputs"]["write"]
                                try:
                                    await story_vram.hold(write_id)
                                except _InterruptExc:
                                    events.append(("hold_interrupted", pid))
                            else:
                                events.append(("render_start", pid))
                                worker_done.set()
                                return
                        finally:
                            comfy_client.running.remove(item)
                    else:
                        await asyncio.sleep(0.005)

            worker_task = asyncio.create_task(prompt_worker())
            try:
                out = await asyncio.wait_for(
                    image_descriptions.describe_continuity(
                        [{"kind": "video_frame", "scope": "full"}],
                        None,
                        wf,
                        state={},
                        extract_fn=lambda s, f: png,
                        local_turn_timeout=1.0,
                    ),
                    timeout=2.0,
                )
                await asyncio.wait_for(worker_done.wait(), timeout=1.0)
            finally:
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass
            return out

        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(story_vram, "IN_PROCESS_INTERRUPT_GRACE_SECONDS", 2.0),
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b.safetensors"]),
            mock.patch.object(image_descriptions, "_pngs_to_comfy_tensors", side_effect=delayed_to_tensors),
            mock.patch.object(story_vram, "Comfy", return_value=comfy_client),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGen}),
            mock.patch.object(comfy.model_management, "InterruptProcessingException", _InterruptExc),
            mock.patch.object(comfy.model_management, "throw_exception_if_processing_interrupted", side_effect=check_interrupt),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append(("unload_all_models",))),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append(("soft_empty_cache",))),
        ):
            out = asyncio.run(run_scenario())

        self.assertEqual(out, {"facts": "", "conflicting_phrases": []})
        self.assertEqual(story_vram.TURNS, {})
        self.assertNotIn(("vl_load", "qwen3.5_9b.safetensors"), events)
        self.assertNotIn(("vl_exec_start",), events)
        self.assertIn(("hold_interrupted", "turn-1"), events)
        self.assertIn(("render_start", "render-1"), events)

    def test_comfy_interrupt_on_external_llm_turn_exits_immediately(self):
        import comfy.model_management

        class _InterruptExc(Exception):
            pass

        turn = story_vram.Turn()
        story_vram.TURNS["ext-llm-1"] = turn

        with (
            mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
            mock.patch.object(story_vram, "IN_PROCESS_INTERRUPT_GRACE_SECONDS", 10.0),
            mock.patch.object(comfy.model_management, "InterruptProcessingException", _InterruptExc),
            mock.patch.object(
                comfy.model_management,
                "throw_exception_if_processing_interrupted",
                side_effect=_InterruptExc("interrupted"),
            ),
            mock.patch.object(comfy.model_management, "unload_all_models"),
            mock.patch.object(comfy.model_management, "soft_empty_cache"),
        ):
            with self.assertRaises(_InterruptExc):
                asyncio.run(asyncio.wait_for(story_vram.hold("ext-llm-1"), timeout=0.5))

        self.assertTrue(turn.ready.is_set())
        self.assertTrue(turn.interrupted.is_set())
        self.assertFalse(turn.in_process_gpu.is_set())
        self.assertFalse(turn.owns_gpu.is_set())

    def test_interrupting_release_gate_prevents_gpu_prompt_and_aborts_fast_path_ai(self):
        import comfy.model_management

        class _InterruptExc(Exception):
            pass

        server = _FakePromptServer(number=10)
        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = types.SimpleNamespace(instance=server)
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "qwen3")

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        gpu_graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors"}},
            "2": {"class_type": "KSampler", "inputs": {"model": ["1", 0]}},
        }
        events = []
        interrupted = {"flag": False}

        def check_interrupt():
            if interrupted["flag"]:
                raise _InterruptExc("user interrupted")

        async def run_scenario():
            ai_started = asyncio.Event()
            gate_started = asyncio.Event()

            async def slow_complete(*args, **kwargs):
                events.append("ai_start")
                ai_started.set()
                try:
                    await asyncio.sleep(10.0)
                    return "should not finish"
                except asyncio.CancelledError:
                    events.append("ai_cancelled")
                    raise

            async def prompt_worker():
                while server.prompt_queue.waiting:
                    item = server.prompt_queue.waiting.pop(0)
                    server.prompt_queue.running.append(item)
                    _, pid, prompt, _, _, _ = item
                    try:
                        if "h3c_release" in prompt:
                            rel_id = prompt["h3c_release"]["inputs"]["release_id"]
                            events.append(("gate_start", pid))
                            gate_started.set()
                            try:
                                await story_node.H3C_ReleaseLocalAI.execute(rel_id)
                                events.append(("gate_done", pid))
                            except _InterruptExc:
                                events.append(("gate_interrupted", pid))
                        else:
                            events.append(("gpu_start", pid))
                    finally:
                        server.prompt_queue.running.remove(item)

            with (
                mock.patch.dict("sys.modules", {"server": fake_server_mod}),
                mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
                mock.patch.object(comfy.model_management, "InterruptProcessingException", _InterruptExc),
                mock.patch.object(comfy.model_management, "throw_exception_if_processing_interrupted", side_effect=check_interrupt),
                mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
                mock.patch.object(story_vram, "TURN_INTERRUPT_POLL_SECONDS", 0.01),
                mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
                mock.patch.object(vram_fit, "raw_free_vram", return_value=8 * vram_fit.GIB),
                mock.patch.object(vram_fit, "comfy_has_loaded_models", return_value=False),
                mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
                mock.patch.object(story_vram, "take_turn", side_effect=AssertionError("should use fast path")),
                mock.patch.object(story_backend, "load_ai_settings", side_effect=story_backend._default_settings),
                mock.patch.object(story_backend.story_keys, "key_for", return_value=None),
                mock.patch.object(llm, "complete", side_effect=slow_complete),
            ):
                ai_task = asyncio.create_task(
                    story_backend.generate_text("sys", "usr", settings=local_settings, comfy=story_vram.Comfy())
                )
                await asyncio.wait_for(ai_started.wait(), timeout=1.0)

                target_id = str(uuid.uuid4())
                payload = story_vram.on_prompt_handler({"prompt": gpu_graph, "prompt_id": target_id})
                self.assertEqual(payload["prompt_id"], target_id)
                server.prompt_queue.put((server.number, target_id, gpu_graph, {}, ["2"], {}))

                worker_task = asyncio.create_task(prompt_worker())
                await asyncio.wait_for(gate_started.wait(), timeout=1.0)
                await asyncio.sleep(0.03)

                # Trigger user interrupt while gate is blocked on _AI_IDLE
                interrupted["flag"] = True
                await asyncio.wait_for(worker_task, timeout=1.0)
                with self.assertRaises(story_vram.TurnInterruptedError):
                    await asyncio.wait_for(ai_task, timeout=1.0)
                return target_id

        target_id = asyncio.run(run_scenario())
        self.assertIn("ai_cancelled", events)
        self.assertTrue(any(ev[0] == "gate_interrupted" for ev in events if isinstance(ev, tuple)))
        self.assertFalse(any(ev[0] == "gpu_start" for ev in events if isinstance(ev, tuple)))
        self.assertIn(target_id, server.prompt_queue.deleted_queue)
        self.assertEqual(server.prompt_queue.waiting, [])
        # Local model remains marked resident so future GPU prompts still know it occupies VRAM
        self.assertIsNotNone(story_vram.get_resident())
        self.assertEqual(story_vram.get_resident().model, "qwen3")
        self.assertFalse(story_vram.has_active_local_ai())
        self.assertEqual(story_vram._FAST_AI_HANDLES, set())

    def test_non_interrupted_gpu_queue_lets_fast_path_ai_finish_then_unloads_and_runs_target(self):
        import comfy.model_management

        server = _FakePromptServer(number=10)
        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = types.SimpleNamespace(instance=server)
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "qwen3")

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        gpu_graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors"}},
            "2": {"class_type": "KSampler", "inputs": {"model": ["1", 0]}},
        }
        events = []

        async def run_scenario():
            ai_started = asyncio.Event()
            allow_ai_finish = asyncio.Event()
            gate_started = asyncio.Event()

            async def slow_complete(*args, **kwargs):
                events.append("ai_start")
                ai_started.set()
                await allow_ai_finish.wait()
                events.append("ai_finish")
                return "Fast path finished cleanly"

            async def fake_unload(base_url, model, key=None):
                events.append(("unload", model))
                return "Unloaded."

            async def prompt_worker():
                while server.prompt_queue.waiting:
                    item = server.prompt_queue.waiting.pop(0)
                    server.prompt_queue.running.append(item)
                    _, pid, prompt, _, _, _ = item
                    try:
                        if "h3c_release" in prompt:
                            rel_id = prompt["h3c_release"]["inputs"]["release_id"]
                            events.append(("gate_start", pid))
                            gate_started.set()
                            await story_node.H3C_ReleaseLocalAI.execute(rel_id)
                            events.append(("gate_done", pid))
                        else:
                            events.append(("gpu_start", pid))
                    finally:
                        server.prompt_queue.running.remove(item)

            with (
                mock.patch.dict("sys.modules", {"server": fake_server_mod}),
                mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {story_vram.RELEASE: object()}),
                mock.patch.object(comfy.model_management, "throw_exception_if_processing_interrupted", lambda: None),
                mock.patch.object(story_vram, "TURN_POLL_SECONDS", 0.01),
                mock.patch.object(story_vram, "TURN_INTERRUPT_POLL_SECONDS", 0.01),
                mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)),
                mock.patch.object(story_vram, "unload", side_effect=fake_unload),
                mock.patch.object(vram_fit, "raw_free_vram", return_value=8 * vram_fit.GIB),
                mock.patch.object(vram_fit, "comfy_has_loaded_models", return_value=False),
                mock.patch.object(vram_fit, "should_unload_local_llm", return_value=(True, "unload")),
                mock.patch.object(story_vram, "take_turn", side_effect=AssertionError("should use fast path")),
                mock.patch.object(story_backend, "load_ai_settings", side_effect=story_backend._default_settings),
                mock.patch.object(story_backend.story_keys, "key_for", return_value=None),
                mock.patch.object(llm, "complete", side_effect=slow_complete),
            ):
                ai_task = asyncio.create_task(
                    story_backend.generate_text("sys", "usr", settings=local_settings, comfy=story_vram.Comfy())
                )
                await asyncio.wait_for(ai_started.wait(), timeout=1.0)

                target_id = str(uuid.uuid4())
                story_vram.on_prompt_handler({"prompt": gpu_graph, "prompt_id": target_id})
                server.prompt_queue.put((server.number, target_id, gpu_graph, {}, ["2"], {}))

                worker_task = asyncio.create_task(prompt_worker())
                await asyncio.wait_for(gate_started.wait(), timeout=1.0)
                await asyncio.sleep(0.03)

                # Without interrupt, fast-path call must NOT be aborted
                self.assertFalse(ai_task.done())
                self.assertFalse(any(h.interrupted.is_set() for h in story_vram._FAST_AI_HANDLES))

                allow_ai_finish.set()
                reply = await asyncio.wait_for(ai_task, timeout=1.0)
                await asyncio.wait_for(worker_task, timeout=1.0)
                return reply, target_id

        reply, target_id = asyncio.run(run_scenario())
        self.assertEqual(reply, "Fast path finished cleanly")
        self.assertIsNone(story_vram.get_resident())
        self.assertFalse(story_vram.has_active_local_ai())
        self.assertEqual(story_vram._FAST_AI_HANDLES, set())
        idx_finish = events.index("ai_finish")
        idx_unload = events.index(("unload", "qwen3"))
        idx_gpu = events.index(("gpu_start", target_id))
        self.assertLess(idx_finish, idx_unload)
        self.assertLess(idx_unload, idx_gpu)


if __name__ == "__main__":
    unittest.main()
