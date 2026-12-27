"""Unit and loopback integration tests for outbound URL validation, DNS rebinding protection,
redirect rejection, per-request Authorization headers, and upstream error sanitization."""

import asyncio
import importlib.util
import ipaddress
import os
import socket
import sys
import types
import unittest
from unittest import mock

import aiohttp
from aiohttp import web


def _ensure_optional_comfy_stubs():
    """Install minimal stubs for ComfyUI-only runtime deps when running outside a ComfyUI checkout."""
    missing_roots = set()
    stub_names = (
        "folder_paths",
        "torch",
        "torch.nn",
        "torch.nn.functional",
        "numpy",
        "av",
        "comfy",
        "comfy.model_management",
        "comfy.nested_tensor",
        "comfy.utils",
        "comfy_api",
        "comfy_api.latest",
        "comfy_api.latest._input_impl",
        "comfy_api.latest._input_impl.video_types",
        "comfy_extras",
        "comfy_extras.nodes_audio",
        "comfy_execution",
        "comfy_execution.graph_utils",
        "safetensors",
        "safetensors.torch",
    )
    for mod_name in stub_names:
        root = mod_name.split(".")[0]
        if root not in sys.modules and root not in missing_roots:
            if importlib.util.find_spec(root) is None:
                missing_roots.add(root)
        if root in missing_roots and mod_name not in sys.modules:
            mod = types.ModuleType(mod_name)
            if mod_name in (
                "torch",
                "torch.nn",
                "comfy",
                "comfy_api",
                "comfy_api.latest",
                "comfy_api.latest._input_impl",
                "comfy_extras",
                "comfy_execution",
                "safetensors",
            ):
                mod.__path__ = []
            if mod_name == "torch":
                mod.Tensor = object
                mod.tensor = lambda *args, **kwargs: args[0] if args else []
                mod.float32 = float
            elif mod_name == "numpy":
                mod.array = lambda *args, **kwargs: args[0] if args else []
                mod.float32 = float
                mod.ndarray = object
            elif mod_name == "comfy_execution.graph_utils":
                mod.ExecutionBlocker = object
            elif mod_name == "comfy_api.latest._input_impl.video_types":
                mod.set_video_color_properties = lambda *args, **kwargs: None
                mod.video_stream_color_space = lambda *args, **kwargs: None
            elif mod_name == "safetensors":
                mod.safe_open = lambda *args, **kwargs: None
                mod.SafetensorError = Exception
            elif mod_name == "safetensors.torch":
                mod.save_file = lambda *args, **kwargs: None
                mod.load_file = lambda *args, **kwargs: {}
            elif mod_name == "comfy_extras.nodes_audio":
                mod.load = lambda *args, **kwargs: None
            elif mod_name == "folder_paths":
                mod.get_system_user_directory = lambda name: os.path.join("/tmp", name)
                mod.get_temp_directory = lambda: "/tmp"
                mod.get_input_directory = lambda: "/tmp"
                mod.get_output_directory = lambda: "/tmp"
                mod.get_filename_list = lambda name: []
                mod.get_folder_paths = lambda name: []
            elif mod_name == "comfy_api.latest":
                class _DummySlot:
                    @staticmethod
                    def Input(*args, **kwargs):
                        return None

                    @staticmethod
                    def Output(*args, **kwargs):
                        return None

                class _DummyIO:
                    ComfyNode = object
                    String = Int = Float = Boolean = Combo = Image = Audio = Latent = Video = AnyType = _DummySlot
                    Schema = staticmethod(lambda **kwargs: kwargs)
                    NodeOutput = staticmethod(lambda *args, **kwargs: args)
                    Custom = staticmethod(lambda *args, **kwargs: _DummySlot)
                    Autogrow = types.SimpleNamespace(
                        Input=lambda *args, **kwargs: None,
                        TemplateNames=lambda *args, **kwargs: None,
                        TemplatePrefix=lambda *args, **kwargs: None,
                    )
                    DynamicCombo = types.SimpleNamespace(
                        Input=lambda *args, **kwargs: None,
                        Option=lambda *args, **kwargs: None,
                    )
                    MultiType = types.SimpleNamespace(Input=lambda *args, **kwargs: None)

                    def __getattr__(self, _name):
                        return _DummySlot

                mod.io = _DummyIO()
                mod.IO = mod.io
                mod.ui = types.SimpleNamespace(
                    PreviewImage=lambda *args, **kwargs: None,
                    SavedResult=lambda *args, **kwargs: None,
                )
            sys.modules[mod_name] = mod


_ensure_optional_comfy_stubs()

from h3_continuity import image_descriptions, llm, story_backend, story_keys, story_vram  # noqa: E402


class _LoopbackServer:
    """Async context manager hosting a real aiohttp.web server on 127.0.0.1."""

    def __init__(self, routes):
        self._routes = routes
        self._runner = None
        self.base_url = ""

    async def __aenter__(self):
        app = web.Application()
        for method, path, handler in self._routes:
            app.router.add_route(method, path, handler)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._runner is not None:
            await self._runner.cleanup()
        return False


class TestOutboundUrlValidation(unittest.TestCase):
    BLOCKED_URLS = (
        "http://169.254.169.254/latest/meta-data",
        "https://169.254.169.254/latest/meta-data",
        "http://169.254.0.1:8080/v1",
        "http://[fd00:ec2::254]/v1",
        "http://[fe80::1]/v1",
        "http://[fe80::1%25eth0]/v1",
        "http://0.0.0.0/v1",
        "http://0.1.2.3/v1",
        "http://[::]/v1",
        "http://224.0.0.1/v1",
        "http://[ff02::1]/v1",
        "http://240.0.0.1/v1",
        "http://255.255.255.255/v1",
        "http://[::ffff:169.254.169.254]/v1",
        "http://[::ffff:0.0.0.0]/v1",
    )

    ALLOWED_LOCAL_AND_PRIVATE_URLS = (
        "http://127.0.0.1:11434/v1",
        "http://[::1]:1234/v1",
        "http://localhost:11434/v1",
        "http://10.0.0.5:8000/v1",
        "http://172.16.0.10:8000/v1",
        "http://192.168.1.50:1234/v1",
        "https://api.example.com/v1",
    )

    def test_host_of_and_validate_outbound_url_reject_blocked_literal_ips(self):
        for url in self.BLOCKED_URLS:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    story_keys.host_of(url)
                with self.assertRaises(ValueError):
                    story_keys.validate_outbound_url(url)

    def test_validate_outbound_url_rejects_dns_resolving_to_blocked_ranges(self):
        blocked_targets = [
            ("169.254.169.254", socket.AF_INET),
            ("fd00:ec2::254", socket.AF_INET6),
            ("fe80::1", socket.AF_INET6),
            ("0.0.0.0", socket.AF_INET),
            ("::", socket.AF_INET6),
            ("224.0.0.1", socket.AF_INET),
            ("::ffff:169.254.169.254", socket.AF_INET6),
        ]
        for ip, family in blocked_targets:
            sockaddr = (ip, 80, 0, 0) if family == socket.AF_INET6 else (ip, 80)
            fake_infos = [(family, socket.SOCK_STREAM, 6, "", sockaddr)]
            with self.subTest(resolved_ip=ip):
                with mock.patch.object(socket, "getaddrinfo", return_value=fake_infos):
                    with self.assertRaises(ValueError):
                        story_keys.validate_outbound_url("http://metadata.attacker.test/v1")

    def test_allows_loopback_and_private_lan_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("H3C_BLOCK_PRIVATE_OUTBOUND", None)
            with mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror("offline")):
                for url in self.ALLOWED_LOCAL_AND_PRIVATE_URLS:
                    with self.subTest(url=url):
                        self.assertTrue(story_keys.host_of(url))
                        self.assertTrue(story_keys.validate_outbound_url(url))

    def test_private_network_guard_env_blocks_loopback_and_rfc1918(self):
        with mock.patch.dict(os.environ, {"H3C_BLOCK_PRIVATE_OUTBOUND": "1"}):
            for url in (
                "http://127.0.0.1:11434/v1",
                "http://[::1]:1234/v1",
                "http://localhost:11434/v1",
                "http://10.0.0.5:8000/v1",
                "http://172.16.0.10:8000/v1",
                "http://192.168.1.50:1234/v1",
            ):
                with self.subTest(url=url):
                    with self.assertRaises(ValueError):
                        story_keys.validate_outbound_url(url)

            # Public IP still allowed when private outbound is disabled.
            public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
            with mock.patch.object(socket, "getaddrinfo", return_value=public_info):
                self.assertEqual(
                    story_keys.validate_outbound_url("https://api.example.com/v1"),
                    "api.example.com",
                )

            # Hostname resolving to RFC 1918 is also rejected when private outbound is disabled.
            lan_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", 80))]
            with mock.patch.object(socket, "getaddrinfo", return_value=lan_info):
                with self.assertRaises(ValueError):
                    story_keys.validate_outbound_url("http://internal.corp.test/v1")

    def test_fe80_removed_from_private_networks_and_may_send(self):
        fe80_net = ipaddress.ip_network("fe80::/10")
        self.assertNotIn(fe80_net, story_keys.PRIVATE_NETWORKS)
        self.assertFalse(story_keys.may_send("http://[fe80::1]/v1"))
        self.assertFalse(story_keys.may_send("https://[fe80::1]/v1"))
        self.assertFalse(story_keys.may_send("http://[fd00:ec2::254]/v1"))
        self.assertFalse(story_keys.may_send("http://169.254.169.254/latest/meta-data"))
        self.assertFalse(story_keys.may_send("http://api.example.com/v1"))

        # Legitimate endpoints continue to be allowed.
        self.assertTrue(story_keys.may_send("https://api.example.com/v1"))
        self.assertTrue(story_keys.may_send("http://localhost:11434/v1"))
        self.assertTrue(story_keys.may_send("http://127.0.0.1:11434/v1"))
        self.assertTrue(story_keys.may_send("http://[::1]:11434/v1"))
        self.assertTrue(story_keys.may_send("http://10.0.0.5:8000/v1"))
        self.assertTrue(story_keys.may_send("http://172.16.0.10:8000/v1"))
        self.assertTrue(story_keys.may_send("http://192.168.1.50:1234/v1"))

    def test_story_backend_normalize_settings_uses_outbound_validator(self):
        with self.assertRaises(ValueError):
            story_backend._normalize_settings({"base_url": "http://169.254.169.254/latest/meta-data"})

        fake_infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]
        with mock.patch.object(socket, "getaddrinfo", return_value=fake_infos):
            with self.assertRaises(ValueError):
                story_backend._normalize_settings({"base_url": "http://rebind.attacker.test/v1"})

        normalized = story_backend._normalize_settings({"base_url": "http://127.0.0.1:11434/v1"})
        self.assertEqual(normalized["base_url"], "http://127.0.0.1:11434/v1")


class TestRedirectsConnectorAndHeaders(unittest.TestCase):
    def test_all_four_clients_reject_301_302_307_308_without_following(self):
        async def run():
            for status_code in (301, 302, 307, 308):
                target_hits = []
                seen_auth = []

                async def redirect_handler(request):
                    seen_auth.append(request.headers.get("Authorization"))
                    return web.Response(
                        status=status_code,
                        headers={"Location": "/secret-target"},
                        text="INTERNAL-REDIRECT-BODY-SHOULD-NOT-LEAK",
                    )

                async def secret_target(request):
                    target_hits.append((request.method, request.path, request.headers.get("Authorization")))
                    return web.json_response({"choices": [{"message": {"content": "leaked"}, "finish_reason": "stop"}]})

                routes = [
                    ("POST", "/v1/chat/completions", redirect_handler),
                    ("GET", "/v1/models", redirect_handler),
                    ("GET", "/api/v1/models", redirect_handler),
                    ("GET", "/api/health", redirect_handler),
                    ("GET", "/secret-target", secret_target),
                    ("POST", "/secret-target", secret_target),
                ]
                async with _LoopbackServer(routes) as srv:
                    base_url = srv.base_url + "/v1"

                    # 1. llm.complete
                    with self.assertRaises(llm.ChatError) as ctx:
                        await llm.complete(
                            base_url,
                            "gpt-test",
                            [{"role": "user", "content": "hi"}],
                            key="sk-secret-token",
                        )
                    self.assertIn("redirect", str(ctx.exception).lower())
                    self.assertNotIn("INTERNAL-REDIRECT-BODY", str(ctx.exception))
                    self.assertNotIn("sk-secret-token", str(ctx.exception))
                    self.assertEqual(target_hits, [], f"llm.complete followed {status_code} redirect")

                    # 2. image_descriptions.has_vision
                    vision = await image_descriptions.has_vision(base_url, "gpt-vision", key="sk-secret-token")
                    self.assertFalse(vision)
                    self.assertEqual(target_hits, [], f"has_vision followed {status_code} redirect")

                    # 3. story_vram.unload
                    sentence = await story_vram.unload(base_url, "gpt-test", key="sk-secret-token")
                    self.assertIn("redirect", sentence.lower())
                    self.assertNotIn("sk-secret-token", sentence)
                    self.assertEqual(target_hits, [], f"story_vram.unload followed {status_code} redirect")

                    # 4. story_vram.is_server_loaded
                    resident = story_vram.ResidentLLM(base_url, "gpt-test", "sk-secret-token", "127.0.0.1", 0.0)
                    loaded = await story_vram.is_server_loaded(resident)
                    self.assertIsNone(loaded)
                    self.assertEqual(target_hits, [], f"story_vram.is_server_loaded followed {status_code} redirect")

                    self.assertTrue(all(h == "Bearer sk-secret-token" for h in seen_auth))

        asyncio.run(run())

    def test_authorization_headers_are_per_request_not_session_level(self):
        async def run():
            real_session_cls = aiohttp.ClientSession
            session_init_kwargs = []
            request_allow_redirects = []

            class SpyClientSession(real_session_cls):
                def __init__(self, *args, **kwargs):
                    session_init_kwargs.append(dict(kwargs))
                    super().__init__(*args, **kwargs)

                def _request(self, method, str_or_url, **kwargs):
                    request_allow_redirects.append((method, str(str_or_url), kwargs.get("allow_redirects"), kwargs.get("headers")))
                    return super()._request(method, str_or_url, **kwargs)

            async def ok_models(_request):
                return web.json_response({"data": [{"id": "vl-1", "supports_vision": True}]})

            async def ok_health(_request):
                return web.json_response({"service": "strata"})

            async def ok_status(_request):
                return web.json_response({"loaded": False, "model": "vl-1"})

            async def ok_chat(_request):
                return web.json_response({"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}]})

            routes = [
                ("POST", "/v1/chat/completions", ok_chat),
                ("GET", "/v1/models", ok_models),
                ("GET", "/api/health", ok_health),
                ("GET", "/v1/status", ok_status),
            ]
            async with _LoopbackServer(routes) as srv:
                base_url = srv.base_url + "/v1"
                with mock.patch.object(aiohttp, "ClientSession", SpyClientSession):
                    reply = await llm.complete(base_url, "vl-1", [{"role": "user", "content": "hi"}], key="sk-abc")
                    self.assertEqual(reply, "hello")
                    self.assertTrue(await image_descriptions.has_vision(base_url, "vl-1", key="sk-abc"))
                    self.assertIn("already unloaded", await story_vram.unload(base_url, "vl-1", key="sk-abc"))
                    resident = story_vram.ResidentLLM(base_url, "vl-1", "sk-abc", "127.0.0.1", 0.0)
                    self.assertFalse(await story_vram.is_server_loaded(resident))

            self.assertEqual(len(session_init_kwargs), 4)
            for kwargs in session_init_kwargs:
                self.assertNotIn("headers", kwargs, "Authorization must not be attached at ClientSession level")
                self.assertIn("connector", kwargs, "Shared validating TCPConnector must be passed to ClientSession")
                self.assertIs(kwargs.get("connector_owner"), False)

            self.assertGreaterEqual(len(request_allow_redirects), 4)
            for method, url, allow_redirects, req_headers in request_allow_redirects:
                self.assertIs(allow_redirects, False, f"{method} {url} must pass allow_redirects=False")
                self.assertEqual((req_headers or {}).get("Authorization"), "Bearer sk-abc")

        asyncio.run(run())

    def test_outbound_connector_blocks_dns_rebinding_at_connect_time(self):
        async def run():
            fake_results = [{
                "hostname": "rebind.attacker.test",
                "host": "169.254.169.254",
                "port": 80,
                "family": socket.AF_INET,
                "proto": socket.IPPROTO_TCP,
                "flags": socket.AI_NUMERICHOST,
            }]
            with mock.patch.object(aiohttp.resolver.DefaultResolver, "resolve", mock.AsyncMock(return_value=fake_results)):
                async with story_keys.outbound_connector() as connector:
                    with self.assertRaises(ValueError):
                        await connector._resolver.resolve("rebind.attacker.test", 80)

        asyncio.run(run())

    def test_clients_reject_blocked_urls_before_connecting(self):
        async def run():
            blocked = "http://169.254.169.254/latest/meta-data"
            with mock.patch.object(aiohttp, "ClientSession", side_effect=AssertionError("must not open ClientSession")):
                with self.assertRaises(ValueError):
                    await llm.complete(blocked, "m", [{"role": "user", "content": "hi"}])
                with self.assertRaises(ValueError):
                    await image_descriptions.has_vision(blocked, "m")
                with self.assertRaises(ValueError):
                    await story_vram.unload(blocked, "m")
                resident = story_vram.ResidentLLM(blocked, "m", None, "169.254.169.254", 0.0)
                with self.assertRaises(ValueError):
                    await story_vram.is_server_loaded(resident)

        asyncio.run(run())

    def test_async_clients_do_not_call_blocking_sync_dns_on_event_loop(self):
        async def run():
            async def ok_models(_request):
                return web.json_response({"data": [{"id": "vl-1", "supports_vision": True}]})

            async def ok_health(_request):
                return web.json_response({"service": "strata"})

            async def ok_status(_request):
                return web.json_response({"loaded": False, "model": "vl-1"})

            async def ok_chat(_request):
                return web.json_response({"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}]})

            routes = [
                ("POST", "/v1/chat/completions", ok_chat),
                ("GET", "/v1/models", ok_models),
                ("GET", "/api/health", ok_health),
                ("GET", "/v1/status", ok_status),
            ]
            async with _LoopbackServer(routes) as srv:
                port = int(srv.base_url.rsplit(":", 1)[1])
                base_url = f"http://async-dns.test:{port}/v1"

                async def fake_async_resolve(_self, host, req_port=0, _family=socket.AF_UNSPEC):
                    return [{
                        "hostname": host,
                        "host": "127.0.0.1",
                        "port": req_port or port,
                        "family": socket.AF_INET,
                        "proto": socket.IPPROTO_TCP,
                        "flags": socket.AI_NUMERICHOST,
                    }]

                with mock.patch.object(
                    socket,
                    "getaddrinfo",
                    side_effect=AssertionError("blocking socket.getaddrinfo must not run in async clients"),
                ), mock.patch.object(aiohttp.resolver.DefaultResolver, "resolve", fake_async_resolve):
                    reply = await llm.complete(base_url, "vl-1", [{"role": "user", "content": "hi"}])
                    self.assertEqual(reply, "hello")
                    self.assertTrue(await image_descriptions.has_vision(base_url, "vl-1"))
                    self.assertIn("already unloaded", await story_vram.unload(base_url, "vl-1"))
                    resident = story_vram.ResidentLLM(base_url, "vl-1", None, f"async-dns.test:{port}", 0.0)
                    self.assertFalse(await story_vram.is_server_loaded(resident))

        asyncio.run(run())


class TestProviderErrorSanitization(unittest.TestCase):
    def test_provider_text_does_not_reflect_non_json_bodies(self):
        html_body = "<html><body>AWS AccessKeyId=AKIAIOSFODNN7EXAMPLE SecretAccessKey=secret</body></html>"
        self.assertEqual(llm.provider_text(html_body), "")
        self.assertEqual(llm.provider_text("ami-id\nhostname\niam/security-credentials/"), "")

    def test_provider_text_sanitizes_and_limits_json_errors(self):
        long_msg = "Invalid request\nwith Bearer supersecrettoken12345 " + ("x" * 400)
        cleaned = llm.provider_text('{"error": {"message": "' + long_msg.replace("\n", "\\n") + '"}}')
        self.assertNotIn("\n", cleaned)
        self.assertNotIn("supersecrettoken12345", cleaned)
        self.assertIn("Bearer [redacted]", cleaned)
        self.assertLessEqual(len(cleaned), llm.MAX_PROVIDER_ERROR_CHARS + 3)

    def test_llm_complete_hides_non_json_error_body_and_preserves_json_capability_flags(self):
        async def run():
            async def html_500(_request):
                return web.Response(status=500, text="<html>SECRET_INTERNAL_STACK_TRACE</html>", content_type="text/html")

            async def json_400(_request):
                return web.json_response(
                    {"error": {"message": "This model does not support image inputs with sk-live-999"}},
                    status=400,
                )

            async with _LoopbackServer([("POST", "/v1/chat/completions", html_500)]) as srv:
                with self.assertRaises(llm.ChatError) as ctx:
                    await llm.complete(srv.base_url + "/v1", "m", [{"role": "user", "content": "hi"}], key="sk-live-999")
                self.assertNotIn("SECRET_INTERNAL_STACK_TRACE", str(ctx.exception))
                self.assertEqual(ctx.exception.reason, "")
                self.assertIn("answered 500.", str(ctx.exception))

            async with _LoopbackServer([("POST", "/v1/chat/completions", json_400)]) as srv:
                with self.assertRaises(llm.ChatError) as ctx:
                    await llm.complete(
                        srv.base_url + "/v1",
                        "m",
                        [{"role": "user", "content": "hi", "pictures": [{"label": "p", "url": "data:image/jpeg;base64,AA=="}]}],
                        key="sk-live-999",
                        pictures=True,
                    )
                self.assertTrue(ctx.exception.refuses_pictures)
                self.assertNotIn("sk-live-999", str(ctx.exception))
                self.assertNotIn("sk-live-999", ctx.exception.reason)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
