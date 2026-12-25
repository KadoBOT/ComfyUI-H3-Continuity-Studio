"""Tests for local model server VRAM unloading across Unsloth Studio, Strata, Basalt, Ollama, LM Studio, and generic endpoints."""

import asyncio
import inspect
import json
import unittest
from contextlib import asynccontextmanager
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import image_descriptions, story_job, story_vram  # noqa: E402


def _json_required(handler):
    async def wrapped(request):
        if request.content_type != "application/json":
            return web.json_response({"error": "Content-Type must be application/json"}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"error": "Invalid JSON"}, status=400)
        res = handler(request, body)
        return await res if inspect.isawaitable(res) else res

    return wrapped


class StoryVramUnloadTest(unittest.IsolatedAsyncioTestCase):
    async def _serve(self, routes):
        app = web.Application()
        for method, path, handler in routes:
            if not asyncio.iscoroutinefunction(handler):
                async def _async_handler(request, _fn=handler):
                    res = _fn(request)
                    return await res if inspect.isawaitable(res) else res
                app.router.add_route(method, path, _async_handler)
            else:
                app.router.add_route(method, path, handler)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        return f"http://{server.host}:{server.port}/v1", f"{server.host}:{server.port}"

    async def test_basalt_unloads_with_json_on_v1_unload_and_reports_success(self):
        seen = []

        async def health(request):
            return web.json_response({"service": "basalt", "status": "ok"})

        @_json_required
        async def unload_v1(request, body):
            seen.append((request.path, request.content_type, body, request.headers.get("Authorization")))
            return web.json_response({"status": "unloaded", "model": body.get("model")})

        url, _ = await self._serve([
            ("GET", "/api/health", health),
            ("POST", "/v1/unload", unload_v1),
            ("POST", "/unload", unload_v1),
        ])

        outcome = await story_vram.unload(url, "qwen3-vl", key="secret-token")
        self.assertEqual(outcome, "Basalt unloaded the model.")
        self.assertTrue(story_vram.succeeded(outcome))
        self.assertEqual(seen, [("/v1/unload", "application/json", {"model": "qwen3-vl"}, "Bearer secret-token")])

    async def test_basalt_handles_not_loaded_and_empty_model_with_json_body(self):
        for response in (
            lambda: web.json_response({"status": "not_loaded"}),
            lambda: web.json_response({"status": "not loaded"}),
            lambda: web.json_response({"unloaded": False}),
            lambda: web.Response(status=200, text="not loaded"),
        ):
            seen = []

            async def health(request):
                return web.json_response({"service": "basalt"})

            @_json_required
            async def unload_v1(request, body):
                seen.append((request.content_type, body))
                return response()

            url, _ = await self._serve([
                ("GET", "/api/health", health),
                ("POST", "/v1/unload", unload_v1),
            ])
            outcome = await story_vram.unload(url, "")
            self.assertEqual(outcome, "Basalt had already unloaded the model.")
            self.assertTrue(story_vram.succeeded(outcome))
            self.assertEqual(seen, [("application/json", {})])

    async def test_200_still_loaded_reports_not_unloaded(self):
        url, host = await self._serve([
            ("POST", "/unload", _json_required(lambda r, b: web.json_response({"loaded": True, "unloaded": False}))),
        ])
        outcome = await story_vram.unload(url, "m")
        self.assertEqual(outcome, f"{host} answered the unload but still has the model loaded.")
        self.assertFalse(story_vram.succeeded(outcome))

    async def test_basalt_falls_back_from_404_or_405_to_root_unload(self):
        for reject_status in (404, 405):
            calls = []

            async def health(request):
                return web.json_response({"service": "basalt"})

            async def reject(request):
                calls.append(("v1", request.method))
                return web.Response(status=reject_status, text="not supported")

            @_json_required
            async def unload_root(request, body):
                calls.append(("root", body))
                return web.json_response({"status": "unloaded"})

            url, _ = await self._serve([
                ("GET", "/api/health", health),
                ("POST", "/v1/unload", reject),
                ("POST", "/unload", unload_root),
            ])
            outcome = await story_vram.unload(url, "basalt-model")
            self.assertEqual(outcome, "Basalt unloaded the model.")
            self.assertEqual(calls, [("v1", "POST"), ("root", {"model": "basalt-model"})])

    async def test_basalt_409_busy_stops_and_reports_kept_loaded(self):
        for status_body, expected_reason in (
            (web.json_response({"detail": "generation in progress"}, status=409), "generation in progress"),
            (web.Response(status=409, text=""), "the server is busy"),
        ):
            calls = []

            async def health(request):
                return web.json_response({"service": "basalt"})

            @_json_required
            async def busy_v1(request, body):
                calls.append("/v1/unload")
                return status_body

            @_json_required
            async def unload_root(request, body):
                calls.append("/unload")
                return web.json_response({"status": "unloaded"})

            url, _ = await self._serve([
                ("GET", "/api/health", health),
                ("POST", "/v1/unload", busy_v1),
                ("POST", "/unload", unload_root),
            ])
            outcome = await story_vram.unload(url, "qwen3")
            self.assertEqual(outcome, f"Basalt kept the model loaded: {expected_reason}.")
            self.assertFalse(story_vram.succeeded(outcome))
            self.assertEqual(calls, ["/v1/unload"])

    async def test_401_and_403_refused_and_key_scrubbed(self):
        for code in (401, 403):
            async def health(request):
                return web.json_response({"service": "basalt"})

            async def denied(request):
                return web.json_response({"error": "bad key secret-xyz"}, status=code)

            url, host = await self._serve([
                ("GET", "/api/health", health),
                ("POST", "/v1/unload", denied),
            ])
            outcome = await story_vram.unload(url, "m", key="secret-xyz")
            self.assertEqual(outcome, story_vram.REFUSED.format(host=host))
            self.assertNotIn("secret-xyz", outcome)
            self.assertFalse(story_vram.succeeded(outcome))

        async def health_denied(request):
            return web.Response(status=401, text="Unauthorized")

        url, host = await self._serve([("GET", "/api/health", health_denied)])
        outcome = await story_vram.unload(url, "m", key="secret-xyz")
        self.assertEqual(outcome, story_vram.REFUSED.format(host=host))

    async def test_strata_uses_status_model_and_confirms_unload(self):
        state = {"loaded": True, "model": "strata-loaded-id"}
        seen = []

        async def health(request):
            return web.json_response({"service": "strata"})

        async def status_ep(request):
            return web.json_response(state)

        @_json_required
        async def unload_v1(request, body):
            seen.append(body)
            state["loaded"] = False
            return web.json_response({"status": "unloaded"})

        url, _ = await self._serve([
            ("GET", "/api/health", health),
            ("GET", "/v1/status", status_ep),
            ("POST", "/v1/unload", unload_v1),
        ])
        outcome = await story_vram.unload(url, "alias-name")
        self.assertEqual(outcome, "Strata unloaded the model; the next request loads it again.")
        self.assertTrue(story_vram.succeeded(outcome))
        self.assertEqual(seen, [{"model": "strata-loaded-id"}])

        outcome_already = await story_vram.unload(url, "alias-name")
        self.assertEqual(outcome_already, "Strata had already unloaded the model.")
        self.assertTrue(story_vram.succeeded(outcome_already))

    async def test_strata_unconfirmed_unload_reports_failure(self):
        async def health(request):
            return web.json_response({"service": "strata"})

        async def status_ep(request):
            return web.json_response({"loaded": True, "model": "m"})

        @_json_required
        async def unload_v1(request, body):
            return web.json_response({"status": "unloaded"})

        url, _ = await self._serve([
            ("GET", "/api/health", health),
            ("GET", "/v1/status", status_ep),
            ("POST", "/v1/unload", unload_v1),
        ])
        outcome = await story_vram.unload(url, "m")
        self.assertEqual(outcome, "Strata answered the unload but did not confirm the model was unloaded.")
        self.assertFalse(story_vram.succeeded(outcome))

    async def test_generic_servers_work_with_any_or_missing_health_service(self):
        # 1. Arbitrary service name ("bolt") exposing only /unload
        @_json_required
        async def bolt_unload(request, body):
            return web.json_response({"ok": True})

        url, _ = await self._serve([
            ("GET", "/api/health", lambda r: web.json_response({"service": "bolt"})),
            ("POST", "/unload", bolt_unload),
        ])
        outcome = await story_vram.unload(url, "bolt-model")
        self.assertEqual(outcome, "Bolt unloaded the model.")
        self.assertTrue(story_vram.succeeded(outcome))

        # 2. Absent /api/health (404), only /unload, even if /api/version exists
        @_json_required
        async def generic_unload(request, body):
            return web.json_response({"status": "unloaded"})

        url, host = await self._serve([
            ("GET", "/api/version", lambda r: web.json_response({"version": "1.2.3"})),
            ("POST", "/unload", generic_unload),
        ])
        outcome = await story_vram.unload(url, "m")
        self.assertEqual(outcome, f"{host} unloaded the model.")
        self.assertTrue(story_vram.succeeded(outcome))

        # 3. /api/health present without "service" key, only /v1/unload
        url, host = await self._serve([
            ("GET", "/api/health", lambda r: web.json_response({"status": "healthy"})),
            ("POST", "/v1/unload", generic_unload),
        ])
        outcome = await story_vram.unload(url, "m")
        self.assertEqual(outcome, f"{host} unloaded the model.")
        self.assertTrue(story_vram.succeeded(outcome))

    async def test_unknown_server_falls_through_after_404_and_405(self):
        url, host = await self._serve([
            ("POST", "/v1/unload", lambda r: web.Response(status=405)),
            ("POST", "/unload", lambda r: web.Response(status=404)),
        ])
        outcome = await story_vram.unload(url, "m")
        self.assertEqual(outcome, story_vram.UNKNOWN.format(host=host))
        self.assertFalse(story_vram.succeeded(outcome))

    async def test_unsloth_studio_flow_preserved(self):
        state = {"active_model": "Qwen", "model_identifier": "qwen-id"}
        seen = []

        async def status_ep(request):
            return web.json_response(state)

        @_json_required
        async def unload_v1(request, body):
            seen.append(body)
            state.clear()
            return web.json_response({"ok": True})

        url, _ = await self._serve([
            ("GET", "/api/health", lambda r: web.json_response({"service": "Unsloth UI Backend"})),
            ("GET", "/v1/status", status_ep),
            ("POST", "/v1/unload", unload_v1),
            ("GET", "/api/settings/openai-auto-switch", lambda r: web.json_response({"enabled": False})),
        ])
        outcome = await story_vram.unload(url, "default")
        self.assertEqual(seen, [{"model_path": "qwen-id"}])
        self.assertTrue(outcome.startswith("Unsloth Studio unloaded the model."))
        self.assertIn("auto-switch is off", outcome)
        self.assertTrue(story_vram.succeeded(outcome))

    async def test_lm_studio_and_ollama_flows_preserved(self):
        lm_calls = []

        @_json_required
        async def lm_unload(request, body):
            lm_calls.append(body)
            return web.json_response({})

        lm_url, _ = await self._serve([
            ("GET", "/api/v1/models", lambda r: web.json_response({
                "models": [{"key": "qwen-vl", "loaded_instances": [{"id": "inst-1"}]}]
            })),
            ("POST", "/api/v1/models/unload", lm_unload),
        ])
        lm_out = await story_vram.unload(lm_url, "qwen-vl")
        self.assertEqual(lm_out, "LM Studio unloaded the model.")
        self.assertEqual(lm_calls, [{"instance_id": "inst-1"}])
        self.assertTrue(story_vram.succeeded(lm_out))

        ollama_calls = []

        @_json_required
        async def ollama_chat(request, body):
            ollama_calls.append(body)
            return web.json_response({"done": True})

        ollama_url, _ = await self._serve([
            ("GET", "/api/version", lambda r: web.json_response({"version": "0.6.0"})),
            ("POST", "/api/chat", ollama_chat),
        ])
        ollama_out = await story_vram.unload(ollama_url, "llama3")
        self.assertEqual(ollama_out, "Ollama unloaded the model.")
        self.assertEqual(ollama_calls, [{"model": "llama3", "messages": [], "keep_alive": 0}])
        self.assertTrue(story_vram.succeeded(ollama_out))

    async def test_succeeded_rejects_failure_sentences_even_if_reason_quotes_success(self):
        self.assertFalse(story_vram.succeeded("Basalt kept the model loaded: LM Studio unloaded the model."))
        self.assertFalse(story_vram.succeeded("Basalt kept the model loaded: had already unloaded the model."))
        self.assertTrue(story_vram.succeeded("LM Studio unloaded the model"))

    async def test_image_descriptions_accepts_basalt_unload_outcome(self):
        import io
        import os
        import tempfile
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (8, 8), (10, 20, 30)).save(buf, format="PNG")
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(buf.getvalue())
            tmp_path = tmp.name

        url, _ = await self._serve([
            ("GET", "/api/health", lambda r: web.json_response({"service": "basalt"})),
            ("POST", "/v1/unload", _json_required(lambda r, b: web.json_response({"status": "unloaded"}))),
        ])

        @asynccontextmanager
        async def fake_gpu_turn(candidates, free_vram):
            yield True

        async def fake_complete(*args, **kwargs):
            return "A calm hallway."

        try:
            with (
                mock.patch.object(image_descriptions, "snapshot", return_value={"revision": 1}),
                mock.patch.object(image_descriptions, "source_file", return_value=(tmp_path, "src-1", "")),
                mock.patch.object(image_descriptions, "lookup", return_value=None),
                mock.patch.object(image_descriptions, "save", side_effect=lambda src, text, purpose, **kw: {
                    "source": src, "text": text, "format": purpose,
                }),
                mock.patch.object(image_descriptions, "providers", return_value=({
                    "base_url": url, "model": "qwen-vl", "vision_model": "qwen-vl", "free_vram": True,
                }, [])),
                mock.patch.object(image_descriptions, "has_vision", return_value=True),
                mock.patch.object(image_descriptions, "gpu_turn", side_effect=fake_gpu_turn),
                mock.patch.object(image_descriptions.story_keys, "key_for", return_value=None),
                mock.patch.object(image_descriptions.llm, "complete", side_effect=fake_complete),
                mock.patch.object(story_vram, "Comfy", side_effect=ImportError),
                mock.patch.object(story_job.JOBS, "busy", return_value=None),
            ):
                result = await image_descriptions.handle({"action": "resolve", "purpose": image_descriptions.IDENTITY})
        finally:
            os.unlink(tmp_path)

        self.assertTrue(result["ok"])
        self.assertEqual(result["description"]["text"], "A calm hallway.")


if __name__ == "__main__":
    unittest.main()
