"""Tests for h3_continuity.story_backend, H3C_Timeline.text_generator lazy socket, and /h3c/story/settings routes."""

import asyncio
import copy
import inspect
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import llm, project_store, routes, still_nodes, stills, story_backend, story_inputs, story_keys, story_vram, timeline_node, vram_fit  # noqa: E402


def _reset_story_vram():
    with story_vram._STATE_LOCK:
        story_vram._RESIDENT = None
        story_vram._ACTIVE_AI_CALLS = 0
        story_vram._FAST_AI_HANDLES.clear()
        story_vram._AI_IDLE.set()
        story_vram._RELEASE_DONE = None
        story_vram.RELEASES.clear()
    story_vram.TURNS.clear()


class _FakeComfy:
    """In-memory ComfyUI queue stub matching story_vram.Comfy's interface."""

    def __init__(self, reply_text="Generated from ComfyUI", *, busy=False):
        self.reply_text = reply_text
        self._busy = busy
        self.queued = []
        self.forgotten = []
        self.cancelled = []
        self._history = {}

    def busy(self):
        return self._busy

    async def queue(self, prompt, outputs=None, front=False):
        prompt_id = f"p_{len(self.queued) + 1}"
        self.queued.append({"prompt_id": prompt_id, "prompt": copy.deepcopy(prompt), "outputs": outputs, "front": front})
        self._history[prompt_id] = {
            "status": {"messages": []},
            "outputs": {"h3c_text_1": {"text": [self.reply_text]}},
        }
        return prompt_id

    def where(self, prompt_id):
        return "done" if prompt_id in self._history else "gone"

    def history(self, prompt_id):
        return self._history.get(prompt_id, {})

    def forget(self, prompt_id):
        self.forgotten.append(prompt_id)
        self._history.pop(prompt_id, None)

    def cancel(self, prompt_id):
        self.cancelled.append(prompt_id)


def _text_generate_v2_snapshot(*, max_length=512, sampling_mode="on", seed=100, use_default_template=True, flat_seed=False):
    tg_inputs = {
        "clip": ["1", 0],
        "prompt": "old user prompt",
        "max_length": max_length,
        "sampling_mode": sampling_mode,
        "thinking": False,
        "use_default_template": use_default_template,
    }
    if sampling_mode == "on":
        if flat_seed:
            tg_inputs["seed"] = seed
        else:
            tg_inputs["sampling_mode.seed"] = seed
    return {
        "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3_vl_4b.safetensors", "type": "qwen_image"}},
        "2": {"class_type": "TextGenerateV2", "inputs": tg_inputs, "_meta": {"title": "Generate Text"}},
        "3": {
            "class_type": "H3C_Timeline",
            "inputs": {
                "name": "demo",
                "timeline": "{}",
                "text_generator": ["2", 0],
            },
        },
        "99": {"class_type": "KSampler", "inputs": {"seed": 7}},
    }


class _FakeRequest:
    def __init__(self, body=None, query=None):
        self._body = body
        self.query = query or {}

    async def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class StoryBackendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-story-backend-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.user_dir = self.root / "user"
        self.system_dir = self.user_dir / "__system"
        self.input_dir = self.root / "input"
        self.output_dir = self.root / "output"
        self.temp_dir = self.root / "temp"
        for d in (self.system_dir, self.input_dir, self.output_dir, self.temp_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.addCleanup(_reset_story_vram)
        _reset_story_vram()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.system_dir / name),
        ).start()
        mock.patch.object(folder_paths, "get_user_directory", return_value=str(self.user_dir)).start()
        mock.patch.object(folder_paths, "get_input_directory", return_value=str(self.input_dir)).start()
        mock.patch.object(folder_paths, "get_output_directory", return_value=str(self.output_dir)).start()
        mock.patch.object(folder_paths, "get_temp_directory", return_value=str(self.temp_dir)).start()
        mock.patch.object(
            folder_paths,
            "get_directory_by_type",
            side_effect=lambda kind: str({"input": self.input_dir, "output": self.output_dir, "temp": self.temp_dir}[kind]),
        ).start()

    def test_comfy_node_raises_outline_max_length_and_stays_lazy(self):
        schema = timeline_node.H3C_Timeline.define_schema()
        inputs_by_id = {inp.id: inp for inp in schema.inputs}
        self.assertIn("text_generator", inputs_by_id)
        tg_input = inputs_by_id["text_generator"]
        self.assertTrue(tg_input.optional)
        self.assertTrue(tg_input.force_input)
        self.assertTrue(tg_input.rawLink)
        self.assertTrue(tg_input.lazy)
        self.assertIn("MiniMax H3", tg_input.tooltip or "")
        self.assertIn("Generate Text", tg_input.tooltip or "")

        # Verify execute() accepts text_generator so ComfyUI never raises TypeError when wired.
        sig = inspect.signature(timeline_node.H3C_Timeline.execute)
        self.assertIn("text_generator", sig.parameters)
        self.assertIsNone(sig.parameters["text_generator"].default)

        # Verify check_lazy_status omits text_generator so video rendering never evaluates it.
        requested = timeline_node.H3C_Timeline.check_lazy_status(
            timeline=json.dumps({"boxes": [{"id": "b1", "frames": 22, "prompt": "hi"}]}),
            text_generator=None,
        )
        self.assertNotIn("text_generator", requested)

        # Clone TextGenerateV2 with default max_length=512 and min_max_length=2048.
        snapshot = _text_generate_v2_snapshot(max_length=512, sampling_mode="on", seed=100)
        original = copy.deepcopy(snapshot)

        detected = story_backend.detect_text_generator(snapshot, "3")
        self.assertEqual(
            detected,
            {
                "node_id": "2",
                "output_slot": 0,
                "class_type": "TextGenerateV2",
                "supports_system_prompt": True,
                "supports_images": True,
                "max_length": 512,
            },
        )

        comfy = _FakeComfy(reply_text='{"beats": []}')
        result = asyncio.run(
            story_backend.generate_text(
                "You are a film director.",
                "Outline 4 clips.",
                snapshot=snapshot,
                timeline_id="3",
                comfy=comfy,
                min_max_length=2048,
                seed_offset=3,
            )
        )
        self.assertEqual(result, '{"beats": []}')
        self.assertEqual(snapshot, original, "Original snapshot must never be mutated")
        self.assertEqual(len(comfy.queued), 1)
        queued = comfy.queued[0]
        self.assertTrue(queued["front"])
        self.assertEqual(queued["outputs"], ["h3c_text_1"])
        prompt = queued["prompt"]
        self.assertIn("1", prompt)
        self.assertIn("2", prompt)
        self.assertNotIn("3", prompt)
        self.assertNotIn("99", prompt)
        self.assertEqual(prompt["h3c_text_1"], {"class_type": "PreviewAny", "inputs": {"source": ["2", 0]}})
        tg_inputs = prompt["2"]["inputs"]
        self.assertEqual(tg_inputs["max_length"], 2048)
        self.assertEqual(tg_inputs["system_prompt"], "You are a film director.")
        self.assertEqual(tg_inputs["prompt"], "Outline 4 clips.")
        self.assertEqual(tg_inputs["sampling_mode.seed"], 103)

        # Explicit user max_length > 512 is respected; sampling_mode == 'off' does not inject seed.
        snap_custom = _text_generate_v2_snapshot(max_length=4096, sampling_mode="off")
        comfy2 = _FakeComfy(reply_text="ok")
        asyncio.run(
            story_backend.generate_text(
                "sys",
                "usr",
                snapshot=snap_custom,
                timeline_id="3",
                comfy=comfy2,
                min_max_length=2048,
                seed_offset=5,
            )
        )
        tg2 = comfy2.queued[0]["prompt"]["2"]["inputs"]
        self.assertEqual(tg2["max_length"], 4096)
        self.assertNotIn("sampling_mode.seed", tg2)
        self.assertNotIn("seed", tg2)

    def test_comfy_node_supports_api_node_and_custom_prompt_fallback_and_images(self):
        # 1. OpenAIChatNode has no system_prompt -> prepends system to prompt.
        openai_snap = {
            "10": {"class_type": "OpenAIChatNode", "inputs": {"prompt": "", "model": "gpt-4o"}},
            "3": {"class_type": "H3C_Timeline", "inputs": {"name": "demo", "timeline": "{}", "text_generator": ["10", 0]}},
        }
        detected_oai = story_backend.detect_text_generator(openai_snap, "3")
        self.assertFalse(detected_oai["supports_system_prompt"])
        comfy_oai = _FakeComfy(reply_text="openai reply")
        out = asyncio.run(
            story_backend.generate_text(
                "System rule",
                "User request",
                snapshot=openai_snap,
                timeline_id="3",
                comfy=comfy_oai,
            )
        )
        self.assertEqual(out, "openai reply")
        oai_inputs = comfy_oai.queued[0]["prompt"]["10"]["inputs"]
        self.assertNotIn("system_prompt", oai_inputs)
        self.assertIn("System rule", oai_inputs["prompt"])
        self.assertIn("User request", oai_inputs["prompt"])

        # 2. Custom node using `text` instead of `prompt`, with a top-level `seed`.
        custom_snap = {
            "20": {"class_type": "CustomLocalLLM", "inputs": {"text": "old", "seed": 42}},
            "3": {"class_type": "H3C_Timeline", "inputs": {"name": "demo", "timeline": "{}", "text_generator": ["20", 0]}},
        }
        comfy_custom = _FakeComfy(reply_text="custom reply")
        asyncio.run(
            story_backend.generate_text(
                "Sys",
                "Usr",
                snapshot=custom_snap,
                timeline_id="3",
                comfy=comfy_custom,
                seed_offset=2,
            )
        )
        custom_inputs = comfy_custom.queued[0]["prompt"]["20"]["inputs"]
        self.assertIn("Sys", custom_inputs["text"])
        self.assertIn("Usr", custom_inputs["text"])
        self.assertEqual(custom_inputs["seed"], 44)

        # 3. TextGenerateV2 with real PNG images wires valid H3C_StillImageSource payloads executable by stills.load_pixel_source.
        img1 = self.input_dir / "elena.png"
        img2 = self.input_dir / "porch.png"
        Image.new("RGB", (8, 6), (200, 100, 50)).save(img1, format="PNG")
        Image.new("RGB", (4, 4), (20, 80, 160)).save(img2, format="PNG")
        outside = self.root / "outside.png"
        Image.new("RGB", (4, 4), (10, 10, 10)).save(outside, format="PNG")

        tg_snap = _text_generate_v2_snapshot()
        comfy_img = _FakeComfy(reply_text="vision reply")
        asyncio.run(
            story_backend.generate_text(
                "Describe",
                "Look at these.",
                images=[
                    {"file": {"filename": "elena.png", "subfolder": "", "type": "input"}, "label": "Elena"},
                    {"path": str(img2), "label": "Porch"},
                    # Unmappable / invalid images must be skipped instead of emitting crashing payloads:
                    {"path": str(outside), "label": "Outside"},
                    {"path": str(self.input_dir / "does_not_exist.png"), "label": "Missing"},
                    {"file": {"filename": "missing.png", "subfolder": "", "type": "input"}, "label": "MissingFile"},
                    {"file": {"filename": "../escape.png", "subfolder": "", "type": "input"}, "label": "BadFile"},
                    {"pin": {"box": "b1", "moment": 0}, "label": "IncompletePin"},
                ],
                snapshot=tg_snap,
                timeline_id="3",
                comfy=comfy_img,
            )
        )
        queued_prompt = comfy_img.queued[0]["prompt"]
        tg_in = queued_prompt["2"]["inputs"]
        self.assertIn("images.image1", tg_in)
        self.assertIn("images.image2", tg_in)
        self.assertNotIn("images.image3", tg_in)
        src1_id = tg_in["images.image1"][0]
        src2_id = tg_in["images.image2"][0]
        self.assertEqual(queued_prompt[src1_id]["class_type"], "H3C_StillImageSource")
        self.assertEqual(queued_prompt[src2_id]["class_type"], "H3C_StillImageSource")
        src1_json = queued_prompt[src1_id]["inputs"]["source"]
        src2_json = queued_prompt[src2_id]["inputs"]["source"]
        src1_data = json.loads(src1_json)
        src2_data = json.loads(src2_json)
        self.assertEqual(src1_data["file"]["filename"], "elena.png")
        self.assertTrue(src1_data.get("sha256"))
        self.assertEqual(src2_data["file"]["filename"], "porch.png")
        self.assertEqual(src2_data["file"]["type"], "input")
        self.assertTrue(src2_data.get("sha256"))
        # Actually execute H3C_StillImageSource / stills.load_pixel_source on both emitted payloads.
        px1 = stills.load_pixel_source(src1_data)
        self.assertEqual(tuple(px1.shape), (1, 6, 8, 3))
        out2 = still_nodes.H3C_StillImageSource.execute(src2_json)
        self.assertEqual(tuple(out2.args[0].shape), (1, 4, 4, 3))

        # 4. TextGenerateV2 with use_default_template=False prepends system to prompt.
        no_tpl_snap = _text_generate_v2_snapshot(use_default_template=False)
        comfy_notpl = _FakeComfy(reply_text="no template reply")
        asyncio.run(
            story_backend.generate_text(
                "System rule",
                "User beat",
                snapshot=no_tpl_snap,
                timeline_id="3",
                comfy=comfy_notpl,
            )
        )
        notpl_in = comfy_notpl.queued[0]["prompt"]["2"]["inputs"]
        self.assertNotIn("system_prompt", notpl_in)
        self.assertIn("System rule", notpl_in["prompt"])
        self.assertIn("User beat", notpl_in["prompt"])

        # 5. Legacy TextGenerate wires H3C_StillImageSource into single `image` input.
        legacy_tg_snap = {
            "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "gemma.safetensors"}},
            "2": {"class_type": "TextGenerate", "inputs": {"clip": ["1", 0], "prompt": "", "max_length": 512}},
            "3": {"class_type": "H3C_Timeline", "inputs": {"name": "demo", "timeline": "{}", "text_generator": ["2", 0]}},
        }
        comfy_legacy = _FakeComfy(reply_text="legacy vision reply")
        asyncio.run(
            story_backend.generate_text(
                "Sys",
                "Usr",
                images=[{"file": {"filename": "elena.png", "subfolder": "", "type": "input"}, "label": "Elena"}],
                snapshot=legacy_tg_snap,
                timeline_id="3",
                comfy=comfy_legacy,
            )
        )
        legacy_prompt = comfy_legacy.queued[0]["prompt"]
        self.assertIn("image", legacy_prompt["2"]["inputs"])
        legacy_src_id = legacy_prompt["2"]["inputs"]["image"][0]
        self.assertEqual(legacy_prompt[legacy_src_id]["class_type"], "H3C_StillImageSource")

    def test_http_backend_consumes_refuses_format_thinking_stream_pictures_flags(self):
        calls = []

        async def fake_complete(base_url, model, messages, key=None, pictures=True, timeout=llm.REQUEST_SECONDS,
                                reply_format=None, thinking=None, stream=False):
            calls.append({
                "base_url": base_url,
                "model": model,
                "pictures": pictures,
                "reply_format": reply_format,
                "thinking": thinking,
                "stream": stream,
            })
            if len(calls) == 1:
                raise llm.ChatError("format unsupported", refuses_format=True)
            if len(calls) == 2:
                raise llm.ChatError("reasoning_effort unsupported", refuses_thinking=True)
            if len(calls) == 3:
                raise llm.ChatError("stream unsupported", refuses_stream=True)
            if len(calls) == 4:
                raise llm.ChatError("vision unsupported", refuses_pictures=True)
            return "Recovered story text"

        settings = {
            "base_url": "https://api.example.com/v1",
            "model": "story-model",
            "pictures": True,
            "thinking": "medium",
            "preferred_backend": "http",
        }
        with mock.patch.object(llm, "complete", side_effect=fake_complete), \
             mock.patch.object(story_vram, "take_turn") as take_turn, \
             mock.patch.object(story_vram, "unload") as unload:
            reply = asyncio.run(
                story_backend.generate_text(
                    "System prompt",
                    "User prompt",
                    images=[{"label": "Ref 1", "url": "data:image/jpeg;base64,AAAA"}],
                    settings=settings,
                    response_format={"type": "json_schema", "json_schema": {"name": "clip", "schema": {}}},
                )
            )

        self.assertEqual(reply, "Recovered story text")
        self.assertEqual(len(calls), 5)
        self.assertIsNotNone(calls[0]["reply_format"])
        self.assertEqual(calls[0]["thinking"], "medium")
        self.assertTrue(calls[0]["stream"])
        self.assertTrue(calls[0]["pictures"])

        self.assertIsNone(calls[1]["reply_format"])
        self.assertEqual(calls[1]["thinking"], "medium")
        self.assertTrue(calls[1]["stream"])

        self.assertIsNone(calls[2]["reply_format"])
        self.assertIsNone(calls[2]["thinking"])
        self.assertTrue(calls[2]["stream"])

        self.assertIsNone(calls[3]["reply_format"])
        self.assertIsNone(calls[3]["thinking"])
        self.assertFalse(calls[3]["stream"])
        self.assertTrue(calls[3]["pictures"])

        self.assertIsNone(calls[4]["reply_format"])
        self.assertIsNone(calls[4]["thinking"])
        self.assertFalse(calls[4]["stream"])
        self.assertFalse(calls[4]["pictures"])

        # Remote host must never trigger local VRAM turn-taking.
        take_turn.assert_not_called()
        unload.assert_not_called()

        # Fatal non-refusal ChatError must propagate immediately without retrying.
        fatal_calls = 0

        async def fake_fatal(*args, **kwargs):
            nonlocal fatal_calls
            fatal_calls += 1
            raise llm.ChatError("unauthorized")

        with mock.patch.object(llm, "complete", side_effect=fake_fatal):
            with self.assertRaises(llm.ChatError):
                asyncio.run(story_backend.generate_text("sys", "usr", settings=settings))
        self.assertEqual(fatal_calls, 1)

    def test_http_backend_uses_story_vram_only_for_localhost(self):
        events = []

        async def fake_take_turn(comfy, write_id, report):
            events.append(("take_turn", write_id))
            return object()

        async def fake_complete(base_url, model, messages, **kwargs):
            events.append(("complete", base_url, model))
            return "Local reply"

        async def fake_unload(base_url, model, key=None):
            events.append(("unload", base_url, model))
            return "Unloaded."

        def fake_end_turn(comfy, write_id):
            events.append(("end_turn", write_id))

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        with mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn), \
             mock.patch.object(llm, "complete", side_effect=fake_complete), \
             mock.patch.object(story_vram, "unload", side_effect=fake_unload), \
             mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn):
            out = asyncio.run(
                story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy())
            )
        self.assertEqual(out, "Local reply")
        self.assertEqual([e[0] for e in events], ["take_turn", "complete", "end_turn"])
        resident = story_vram.get_resident()
        self.assertIsNotNone(resident)
        self.assertEqual(resident.model, "qwen3")
        self.assertEqual(resident.host, "127.0.0.1:11434")
        self.assertFalse(story_vram.has_active_local_ai())

    def test_http_backend_consecutive_local_call_fast_path_skips_take_turn(self):
        events = []
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "qwen3")

        async def fake_take_turn(*args, **kwargs):
            events.append("take_turn")
            return object()

        async def fake_complete(*args, **kwargs):
            events.append("complete")
            return "Fast reply"

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        with mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn), \
             mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)), \
             mock.patch.object(vram_fit, "raw_free_vram", return_value=4 * vram_fit.GIB), \
             mock.patch.object(vram_fit, "comfy_has_loaded_models", return_value=False), \
             mock.patch.object(llm, "complete", side_effect=fake_complete):
            out = asyncio.run(
                story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy())
            )
        self.assertEqual(out, "Fast reply")
        self.assertEqual(events, ["complete"])
        self.assertFalse(story_vram.has_active_local_ai())
        self.assertEqual(story_vram._FAST_AI_HANDLES, set())

    def test_http_backend_fast_path_abort_handle_cancels_stream_and_preserves_resident(self):
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "qwen3")
        seen_turns = []

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }

        async def run_abort():
            started = asyncio.Event()
            real_run_with_turn = story_vram.run_with_turn

            async def spy_run_with_turn(turn, coro, **kwargs):
                seen_turns.append(turn)
                return await real_run_with_turn(turn, coro, poll_seconds=0.01)

            async def slow_complete(*args, **kwargs):
                started.set()
                await asyncio.sleep(10.0)
                return "never"

            with mock.patch.object(story_vram, "take_turn", side_effect=AssertionError("should use fast path")), \
                 mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)), \
                 mock.patch.object(vram_fit, "raw_free_vram", return_value=4 * vram_fit.GIB), \
                 mock.patch.object(vram_fit, "comfy_has_loaded_models", return_value=False), \
                 mock.patch.object(story_vram, "run_with_turn", side_effect=spy_run_with_turn), \
                 mock.patch.object(llm, "complete", side_effect=slow_complete):
                task = asyncio.create_task(
                    story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy())
                )
                await asyncio.wait_for(started.wait(), timeout=1.0)
                self.assertEqual(len(story_vram._FAST_AI_HANDLES), 1)
                self.assertEqual(story_vram._abort_active_fast_local_ai(), 1)
                with self.assertRaises(story_vram.TurnInterruptedError):
                    await asyncio.wait_for(task, timeout=1.0)

        asyncio.run(run_abort())
        self.assertEqual(len(seen_turns), 1)
        self.assertIsInstance(seen_turns[0], story_vram.FastLocalAIHandle)
        self.assertTrue(seen_turns[0].interrupted.is_set())
        self.assertEqual(story_vram._FAST_AI_HANDLES, set())
        self.assertFalse(story_vram.has_active_local_ai())
        self.assertIsNotNone(story_vram.get_resident())
        self.assertEqual(story_vram.get_resident().model, "qwen3")

    def test_http_backend_falls_back_to_take_turn_when_driver_free_below_2gib_even_without_comfy_models(self):
        events = []
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "qwen3")

        async def fake_take_turn(*args, **kwargs):
            events.append("take_turn")
            return object()

        async def fake_complete(*args, **kwargs):
            events.append("complete")
            return "Fallback reply"

        def fake_end_turn(*args, **kwargs):
            events.append("end_turn")

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        with mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn), \
             mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn), \
             mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)), \
             mock.patch.object(vram_fit, "raw_free_vram", return_value=1 * vram_fit.GIB), \
             mock.patch.object(vram_fit, "comfy_has_loaded_models", return_value=False), \
             mock.patch.object(llm, "complete", side_effect=fake_complete):
            out = asyncio.run(
                story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy())
            )
        self.assertEqual(out, "Fallback reply")
        self.assertEqual(events, ["take_turn", "complete", "end_turn"])

    def test_http_backend_calls_take_turn_when_raw_free_vram_none_and_comfy_probe_raises(self):
        import comfy.model_management as model_management

        events = []
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "qwen3")

        async def fake_take_turn(*args, **kwargs):
            events.append("take_turn")
            return object()

        async def fake_complete(*args, **kwargs):
            events.append("complete")
            return "Safe turn reply"

        def fake_end_turn(*args, **kwargs):
            events.append("end_turn")

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        with mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn), \
             mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn), \
             mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)), \
             mock.patch.object(vram_fit, "raw_free_vram", return_value=None), \
             mock.patch.object(model_management, "cpu_mode", side_effect=RuntimeError("probe boom")), \
             mock.patch.object(llm, "complete", side_effect=fake_complete), \
             self.assertLogs(vram_fit._log, level="WARNING") as logs:
            out = asyncio.run(
                story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy())
            )
        self.assertEqual(out, "Safe turn reply")
        self.assertEqual(events, ["take_turn", "complete", "end_turn"])
        self.assertTrue(any("probe boom" in line for line in logs.output))

    def test_http_backend_falls_back_to_take_turn_on_toctou_fast_claim_rejection(self):
        events = []
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "qwen3")

        async def fake_take_turn(*args, **kwargs):
            events.append("take_turn")
            return object()

        async def fake_complete(*args, **kwargs):
            events.append("complete")
            return "TOCTOU reply"

        def fake_end_turn(*args, **kwargs):
            events.append("end_turn")

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        with mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn), \
             mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn), \
             mock.patch.object(story_vram, "is_server_loaded", mock.AsyncMock(return_value=True)), \
             mock.patch.object(vram_fit, "raw_free_vram", return_value=8 * vram_fit.GIB), \
             mock.patch.object(vram_fit, "comfy_has_loaded_models", return_value=False), \
             mock.patch.object(story_vram, "try_enter_fast_local_ai", return_value=False), \
             mock.patch.object(llm, "complete", side_effect=fake_complete):
            out = asyncio.run(
                story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy())
            )
        self.assertEqual(out, "TOCTOU reply")
        self.assertEqual(events, ["take_turn", "complete", "end_turn"])

    def test_http_backend_switches_local_model_with_forced_release_first(self):
        events = []
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "old-model")

        async def fake_release(*args, **kwargs):
            events.append(("release", kwargs.get("force")))
            story_vram.clear_resident()
            return True

        async def fake_take_turn(*args, **kwargs):
            events.append(("take_turn",))
            return object()

        async def fake_complete(*args, **kwargs):
            events.append(("complete",))
            return "New model reply"

        def fake_end_turn(*args, **kwargs):
            events.append(("end_turn",))

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "new-model",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        with mock.patch.object(story_vram, "release_if_needed", side_effect=fake_release), \
             mock.patch.object(story_vram, "take_turn", side_effect=fake_take_turn), \
             mock.patch.object(story_vram, "end_turn", side_effect=fake_end_turn), \
             mock.patch.object(llm, "complete", side_effect=fake_complete):
            out = asyncio.run(
                story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy())
            )
        self.assertEqual(out, "New model reply")
        self.assertEqual(events, [("release", True), ("take_turn",), ("complete",), ("end_turn",)])
        self.assertEqual(story_vram.get_resident().model, "new-model")

    def test_http_backend_reach_semantics_and_cancelled_error_mark_resident(self):
        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen3",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        # 1. Error with reached=False leaves _RESIDENT is None
        with mock.patch.object(story_vram, "take_turn", mock.AsyncMock(return_value=object())), \
             mock.patch.object(story_vram, "end_turn"), \
             mock.patch.object(llm, "complete", mock.AsyncMock(side_effect=llm.ChatError("refused", reached=False))):
            with self.assertRaises(llm.ChatError):
                asyncio.run(story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy()))
        self.assertIsNone(story_vram.get_resident())
        self.assertFalse(story_vram.has_active_local_ai())

        # 2. ChatError(reached=True) marks resident and exits active_local_ai
        with mock.patch.object(story_vram, "take_turn", mock.AsyncMock(return_value=object())), \
             mock.patch.object(story_vram, "end_turn"), \
             mock.patch.object(llm, "complete", mock.AsyncMock(side_effect=llm.ChatError("bad reply", reached=True))):
            with self.assertRaises(llm.ChatError):
                asyncio.run(story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy()))
        self.assertEqual(story_vram.get_resident().model, "qwen3")
        self.assertFalse(story_vram.has_active_local_ai())

        # 3. CancelledError after entering llm.complete (reached=True) marks resident and exits active_local_ai
        _reset_story_vram()
        with mock.patch.object(story_vram, "take_turn", mock.AsyncMock(return_value=object())), \
             mock.patch.object(story_vram, "end_turn"), \
             mock.patch.object(llm, "complete", mock.AsyncMock(side_effect=asyncio.CancelledError())):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy()))
        self.assertEqual(story_vram.get_resident().model, "qwen3")
        self.assertFalse(story_vram.has_active_local_ai())

    def test_http_backend_already_has_turn_still_marks_resident_without_nested_turn(self):
        # Review Focus #2: job.turn present on localhost skips take_turn/end_turn,
        # still unloads conflicting resident, enters/exits active_local_ai, and calls mark_resident.
        events = []
        story_vram.mark_resident("http://127.0.0.1:11434/v1", "old-model")

        async def fake_release(*args, **kwargs):
            events.append(("release", kwargs.get("force")))
            story_vram.clear_resident()
            return True

        async def fake_complete(*args, **kwargs):
            events.append(("complete", story_vram.has_active_local_ai()))
            return "Held turn reply"

        job = mock.Mock()
        job.id = "job-1"
        job.turn = object()
        job.report = lambda _msg: None
        job.notes = []

        local_settings = {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "new-model",
            "pictures": False,
            "thinking": "off",
            "preferred_backend": "http",
        }
        with mock.patch.object(story_vram, "release_if_needed", side_effect=fake_release), \
             mock.patch.object(story_vram, "take_turn", mock.AsyncMock()) as take_mock, \
             mock.patch.object(story_vram, "end_turn") as end_mock, \
             mock.patch.object(llm, "complete", side_effect=fake_complete):
            out = asyncio.run(
                story_backend.generate_text("sys", "usr", settings=local_settings, comfy=_FakeComfy(), job=job)
            )
        self.assertEqual(out, "Held turn reply")
        take_mock.assert_not_awaited()
        end_mock.assert_not_called()
        self.assertEqual(events, [("release", True), ("complete", True)])
        self.assertEqual(story_vram.get_resident().model, "new-model")
        self.assertFalse(story_vram.has_active_local_ai())

    def test_backend_selection_prefers_wired_node_unless_explicitly_toggled_http(self):
        snapshot = _text_generate_v2_snapshot()
        http_configured = {
            "base_url": "https://api.example.com/v1",
            "model": "gpt-4o",
            "pictures": True,
            "thinking": "off",
            "preferred_backend": "auto",
        }
        # Wired + HTTP configured + default 'auto' -> comfy_node
        self.assertEqual(story_backend.resolve_backend(snapshot, "3", http_configured), "comfy_node")
        # Wired + HTTP configured + explicit 'http' -> http
        self.assertEqual(
            story_backend.resolve_backend(snapshot, "3", {**http_configured, "preferred_backend": "http"}),
            "http",
        )
        # Wired + HTTP NOT configured + explicit 'http' -> falls back to comfy_node
        self.assertEqual(
            story_backend.resolve_backend(snapshot, "3", {"base_url": "", "model": "", "preferred_backend": "http"}),
            "comfy_node",
        )
        # Not wired + HTTP configured -> http
        unwired = {"3": {"class_type": "H3C_Timeline", "inputs": {"name": "demo", "timeline": "{}"}}}
        self.assertEqual(story_backend.resolve_backend(unwired, "3", http_configured), "http")

    def test_settings_persistence_and_routes(self):
        defaults = story_backend.load_ai_settings()
        self.assertEqual(defaults["base_url"], "")
        self.assertEqual(defaults["model"], "")
        self.assertTrue(defaults["pictures"])
        self.assertEqual(defaults["preferred_backend"], "auto")

        saved = story_backend.save_ai_settings({
            "base_url": "https://api.example.com/v1",
            "model": "my-model",
            "pictures": False,
            "thinking": "low",
            "preferred_backend": "http",
            "key": "should-never-be-persisted-here",
        })
        self.assertEqual(saved["base_url"], "https://api.example.com/v1")
        self.assertEqual(saved["model"], "my-model")
        self.assertFalse(saved["pictures"])
        self.assertEqual(saved["thinking"], "low")
        self.assertEqual(saved["preferred_backend"], "http")
        self.assertNotIn("key", saved)

        from h3_continuity import studio_db
        stored_settings = studio_db.setting_get("ai_settings")
        self.assertIsInstance(stored_settings, dict)
        self.assertNotIn("key", stored_settings)
        self.assertNotIn("should-never-be-persisted-here", json.dumps(stored_settings))
        self.assertFalse((Path(project_store.projects_root()) / "_ai_settings.json").exists())
        # Must not show up as a project in project_store.list_projects()
        self.assertEqual(project_store.list_projects(), [])

        # Save host key via existing /h3c/story/key route, then verify GET/POST /h3c/story/settings.
        key_resp = asyncio.run(routes.story_key(_FakeRequest({"base_url": "https://api.example.com/v1", "key": "secret-123"})))
        key_data = json.loads(key_resp.text)
        self.assertTrue(key_data["ok"])
        self.assertIn("api.example.com", key_data["hosts"])

        get_resp = asyncio.run(routes.story_settings_view(_FakeRequest()))
        get_data = json.loads(get_resp.text)
        self.assertTrue(get_data["ok"])
        self.assertTrue(get_data["has_key"])
        self.assertEqual(get_data["host"], "api.example.com")
        self.assertEqual(get_data["settings"]["model"], "my-model")
        self.assertNotIn("secret-123", get_resp.text)

        post_resp = asyncio.run(
            routes.story_settings_save(
                _FakeRequest({
                    "preferred_backend": "auto",
                    "snapshot": _text_generate_v2_snapshot(),
                    "timeline_id": "3",
                })
            )
        )
        post_data = json.loads(post_resp.text)
        self.assertTrue(post_data["ok"])
        self.assertEqual(post_data["settings"]["preferred_backend"], "auto")
        self.assertEqual(post_data["text_generator"]["class_type"], "TextGenerateV2")
        self.assertEqual(post_data["active_backend"], "comfy_node")

        # POST with project_id (and no explicit snapshot/prompt) loads workflow_api from project_store.
        project_store.save_workflow_snapshot(
            "proj-snap",
            {"nodes": []},
            _text_generate_v2_snapshot(),
        )
        post_pid_resp = asyncio.run(
            routes.story_settings_save(
                _FakeRequest({
                    "preferred_backend": "auto",
                    "project_id": "proj-snap",
                    "timeline_id": "3",
                })
            )
        )
        post_pid_data = json.loads(post_pid_resp.text)
        self.assertTrue(post_pid_data["ok"])
        self.assertEqual(post_pid_data["text_generator"]["class_type"], "TextGenerateV2")
        self.assertEqual(post_pid_data["active_backend"], "comfy_node")

        # Non-dict "settings" returns 400.
        bad_resp = asyncio.run(routes.story_settings_save(_FakeRequest({"settings": "bad"})))
        self.assertEqual(bad_resp.status, 400)

        # Corrupt stored ai_settings JSON recovers cleanly to defaults.
        with studio_db.transaction() as db:
            db.execute("UPDATE studio_settings SET value_json = ? WHERE key = ?", ("{not valid json", "ai_settings"))
        self.assertEqual(story_backend.load_ai_settings()["preferred_backend"], "auto")

    def test_comfy_node_respects_pictures_false_and_clears_stale_canvas_links_and_wraps_seed(self):
        img1 = self.input_dir / "elena.png"
        Image.new("RGB", (4, 4), (120, 140, 160)).save(img1, format="PNG")

        # Snapshot with stale canvas images.image1, stale system_prompt link, and max u64 seed.
        snap = _text_generate_v2_snapshot(sampling_mode="on", seed=0xFFFFFFFFFFFFFFFF)
        snap["50"] = {"class_type": "LoadImage", "inputs": {"image": "stale.png"}}
        snap["51"] = {"class_type": "PrimitiveString", "inputs": {"value": "stale system prompt"}}
        snap["2"]["inputs"]["images.image1"] = ["50", 0]
        snap["2"]["inputs"]["system_prompt"] = ["51", 0]

        # 1. pictures=False suppresses image wiring, clears stale images.image1 & system_prompt when system="", and wraps u64 seed.
        comfy = _FakeComfy(reply_text="clean")
        asyncio.run(
            story_backend.generate_text(
                "",
                "Write beat.",
                images=[{"file": {"filename": "elena.png", "subfolder": "", "type": "input"}, "label": "Elena"}],
                snapshot=snap,
                timeline_id="3",
                settings={"pictures": False},
                comfy=comfy,
                seed_offset=1,
            )
        )
        prompt = comfy.queued[0]["prompt"]
        tg_in = prompt["2"]["inputs"]
        self.assertNotIn("images.image1", tg_in)
        self.assertNotIn("system_prompt", tg_in)
        self.assertNotIn("50", prompt, "Orphaned stale LoadImage must be pruned")
        self.assertNotIn("51", prompt, "Orphaned stale system_prompt upstream node must be pruned")
        self.assertEqual(tg_in["sampling_mode.seed"], 0)

        # 2. Legacy TextGenerate clears stale `image` link when images=().
        legacy_snap = {
            "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "gemma.safetensors"}},
            "50": {"class_type": "LoadImage", "inputs": {"image": "stale.png"}},
            "2": {
                "class_type": "TextGenerate",
                "inputs": {
                    "clip": ["1", 0],
                    "prompt": "",
                    "max_length": 512,
                    "image": ["50", 0],
                    "system_prompt": "stale sys",
                },
            },
            "3": {"class_type": "H3C_Timeline", "inputs": {"name": "demo", "timeline": "{}", "text_generator": ["2", 0]}},
        }
        comfy_legacy = _FakeComfy(reply_text="clean legacy")
        asyncio.run(
            story_backend.generate_text(
                "",
                "Write beat.",
                images=(),
                snapshot=legacy_snap,
                timeline_id="3",
                comfy=comfy_legacy,
            )
        )
        legacy_prompt = comfy_legacy.queued[0]["prompt"]
        self.assertNotIn("image", legacy_prompt["2"]["inputs"])
        self.assertNotIn("system_prompt", legacy_prompt["2"]["inputs"])
        self.assertNotIn("50", legacy_prompt)

    def test_idea_images_accept_canonical_and_bare_file_shapes_on_comfy_and_http(self):
        pic_dir = self.input_dir / "h3_pictures"
        pic_dir.mkdir(parents=True, exist_ok=True)
        wrapped_path = pic_dir / "wrapped.png"
        bare_path = pic_dir / "bare.png"
        Image.new("RGB", (4, 4), (200, 40, 40)).save(wrapped_path, format="PNG")
        Image.new("RGB", (4, 4), (40, 200, 40)).save(bare_path, format="PNG")

        images = [
            {"file": {"filename": "wrapped.png", "subfolder": "h3_pictures", "type": "input"}, "label": "Wrapped"},
            {"filename": "bare.png", "subfolder": "h3_pictures", "type": "input", "label": "Bare"},
        ]

        # 1. ComfyUI TextGenerateV2 receives both images as H3C_StillImageSource nodes.
        snap = _text_generate_v2_snapshot()
        prompt, node_id, _ = story_backend.build_comfy_prompt(snap, "3", "sys", "usr", images=images)
        tg_in = prompt[node_id]["inputs"]
        self.assertIn("images.image1", tg_in)
        self.assertIn("images.image2", tg_in)
        src1 = json.loads(prompt[tg_in["images.image1"][0]]["inputs"]["source"])
        src2 = json.loads(prompt[tg_in["images.image2"][0]]["inputs"]["source"])
        self.assertEqual(src1["file"]["filename"], "wrapped.png")
        self.assertEqual(src2["file"]["filename"], "bare.png")

        # 2. HTTP backend prepares data URLs for both wrapped and bare idea images.
        prepared = asyncio.run(story_backend._prepare_http_pictures(images))
        self.assertEqual(len(prepared), 2)
        self.assertEqual([p["label"] for p in prepared], ["Wrapped", "Bare"])
        for entry in prepared:
            self.assertTrue(entry["url"].startswith("data:image/"))

    def test_prepare_http_pictures_enforces_comfy_containment_and_data_urls(self):
        outside_dir = self.root / "outside"
        outside_dir.mkdir(parents=True, exist_ok=True)
        canary_path = outside_dir / "canary.png"
        Image.new("RGB", (64, 64), (17, 193, 97)).save(canary_path, format="PNG")

        in_root_dir = self.output_dir / "h3_sequences" / "demo"
        in_root_dir.mkdir(parents=True, exist_ok=True)
        legit_output_path = in_root_dir / "seg_0001_last.png"
        Image.new("RGB", (8, 8), (30, 80, 200)).save(legit_output_path, format="PNG")

        blocked_images = [
            {"label": "canary-abs", "path": str(canary_path)},
            {"label": "canary-trav-path", "path": str(self.input_dir / ".." / "outside" / "canary.png")},
            {"label": "canary-trav-sub", "file": {"filename": "canary.png", "subfolder": "../outside", "type": "input"}},
            {"label": "canary-trav-name", "file": {"filename": "../outside/canary.png", "subfolder": "", "type": "input"}},
            {"label": "ssrf-http", "url": "http://127.0.0.1:8080/internal.png"},
            {"label": "ssrf-https", "url": "https://example.com/secret.png"},
            {"label": "ssrf-file", "url": f"file://{canary_path}"},
            {"label": "bad-svg-data", "url": "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4="},
        ]

        symlink_path = self.input_dir / "escape_link.png"
        try:
            os.symlink(canary_path, symlink_path)
        except (OSError, NotImplementedError):
            symlink_path = None
        if symlink_path is not None:
            blocked_images.extend([
                {"label": "canary-symlink-file", "file": {"filename": "escape_link.png", "subfolder": "", "type": "input"}},
                {"label": "canary-symlink-path", "path": str(symlink_path)},
            ])

        class _Job:
            def __init__(self):
                self.notes = []

        job = _Job()
        with mock.patch.object(llm, "picture_url", wraps=llm.picture_url) as spy_pic:
            prepared = asyncio.run(story_backend._prepare_http_pictures(blocked_images, job=job))
            self.assertEqual(prepared, [])
            spy_pic.assert_not_called()
        self.assertEqual(len(job.notes), len(blocked_images))

        # Legitimate data:image/png URL (e.g. sample_chunk_keyframes) and in-root legacy output path still work.
        valid_data_url = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        allowed = [
            {"label": "Keyframe 0", "url": valid_data_url},
            {"label": "Prev last frame", "path": str(legit_output_path)},
        ]
        prepared_ok = asyncio.run(story_backend._prepare_http_pictures(allowed))
        self.assertEqual(len(prepared_ok), 2)
        self.assertEqual(prepared_ok[0], {"label": "Keyframe 0", "url": valid_data_url})
        self.assertEqual(prepared_ok[1]["label"], "Prev last frame")
        self.assertTrue(prepared_ok[1]["url"].startswith("data:image/jpeg;base64,"))

    @unittest.skipUnless(os.name == "posix", "POSIX file permission check")
    def test_story_key_route_enforces_owner_only_permissions(self):
        old_umask = os.umask(0o022)
        try:
            key_resp = asyncio.run(
                routes.story_key(
                    _FakeRequest({"base_url": "https://example.invalid", "key": "h3c-audit-marker-key"})
                )
            )
        finally:
            os.umask(old_umask)

        key_data = json.loads(key_resp.text)
        self.assertTrue(key_data["ok"])
        self.assertIn("example.invalid", key_data["hosts"])

        key_dir = self.system_dir / story_keys.FOLDER
        key_file = key_dir / "keys.json"
        dir_mode = stat.S_IMODE(os.stat(key_dir).st_mode)
        file_mode = stat.S_IMODE(os.stat(key_file).st_mode)
        self.assertEqual(dir_mode & 0o077, 0, f"permissive dir mode: {oct(dir_mode)}")
        self.assertEqual(file_mode & 0o077, 0, f"permissive file mode: {oct(file_mode)}")


if __name__ == "__main__":
    unittest.main()
