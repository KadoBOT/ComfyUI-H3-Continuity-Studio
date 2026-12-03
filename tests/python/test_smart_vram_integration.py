"""Integration tests for H3C_ReleaseLocalAI node, routes hook ordering, NativeQueue, and describe_continuity."""

import asyncio
from contextlib import asynccontextmanager
import io
import json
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
        self.puts = []

    def put(self, item):
        self.puts.append(item)
        self.waiting.append(item)
        self.waiting.sort(key=lambda row: row[0])

    def get_current_queue_volatile(self):
        return list(self.running), list(self.waiting)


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


if __name__ == "__main__":
    unittest.main()
