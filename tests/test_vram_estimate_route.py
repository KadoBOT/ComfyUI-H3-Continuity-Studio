"""Host unit tests for pre-render VRAM estimation and risk tier computation."""

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_vram_fit():
    """Import h3_continuity.vram_fit without requiring ComfyUI or torch."""
    pkg_name = "h3_continuity"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(REPO_ROOT / pkg_name)]
        sys.modules[pkg_name] = pkg
    mod_name = f"{pkg_name}.vram_fit"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, REPO_ROOT / pkg_name / "vram_fit.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


vram_fit = _load_vram_fit()
GIB = vram_fit.GIB


class _ResidentStub:
    def __init__(self, model="qwen2.5:14b", host="127.0.0.1:11434"):
        self.model = model
        self.host = host


class VramEstimateTest(unittest.TestCase):
    def test_degrades_gracefully_when_telemetry_unavailable(self):
        result = vram_fit.estimate_render_vram(
            prompt={"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors"}}},
            workload={"step_count": 2, "total_frames": 100, "max_clip_frames": 56},
            probe_telemetry=False,
            effective_free_info=None,
            raw_free_bytes=None,
        )
        self.assertTrue(result["ok"])
        self.assertFalse(result["telemetry_available"])
        self.assertEqual(result["risk"], "unknown")
        self.assertIsNone(result["free_vram_bytes"])
        self.assertIsNone(result["total_vram_bytes"])
        self.assertIsNone(result["estimated_duration_ms"])

    def test_safe_tight_and_high_risk_tiers(self):
        prompt = {"1": {"class_type": "H3C_Timeline", "inputs": {}}}
        known_est = vram_fit.PromptVramEstimate(True, True, 10 * GIB, False, "known video loaders")
        min_inf = int(1.5 * GIB)

        with mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=known_est):
            # Required = 10 + 1.5 + 6 = 17.5 GiB
            safe = vram_fit.estimate_render_vram(
                prompt=prompt,
                workload={"step_count": 2, "total_frames": 90, "max_clip_frames": 56},
                timing={"ms_per_step": 1500, "steps_per_clip": 20},
                effective_free_info=(20 * GIB, 24 * GIB),
                raw_free_bytes=19 * GIB,
                min_inference_bytes=min_inf,
                probe_telemetry=False,
            )
            self.assertEqual(safe["risk"], "safe")
            self.assertTrue(safe["telemetry_available"])
            self.assertEqual(safe["free_vram_bytes"], 20 * GIB)
            self.assertEqual(safe["total_vram_bytes"], 24 * GIB)
            self.assertEqual(safe["estimated_peak_vram_bytes"], 10 * GIB)
            self.assertEqual(safe["safety_margin_bytes"], vram_fit.VIDEO_SAFETY_MARGIN_BYTES)
            self.assertEqual(safe["estimated_duration_ms"], 60000)
            self.assertEqual(safe["mitigations"], [])

            # Tight: 14 GiB free >= 11.5 GiB bare, < 17.5 GiB with safety margin
            tight = vram_fit.estimate_render_vram(
                prompt=prompt,
                workload={"step_count": 2, "total_frames": 90, "max_clip_frames": 56},
                resident_llm=_ResidentStub(),
                effective_free_info=(14 * GIB, 24 * GIB),
                min_inference_bytes=min_inf,
                probe_telemetry=False,
            )
            self.assertEqual(tight["risk"], "tight")
            self.assertTrue(tight["local_llm_resident"])
            self.assertEqual(tight["local_llm_model"], "qwen2.5:14b")
            mit_ids = [m["id"] for m in tight["mitigations"]]
            self.assertIn("unload_local_llm", mit_ids)
            self.assertIn("enable_vae_chunking", mit_ids)
            self.assertIn("lower_clip_duration", mit_ids)

            # High risk: 9 GiB free < 11.5 GiB bare
            high = vram_fit.estimate_render_vram(
                prompt=prompt,
                workload={"step_count": 1, "total_frames": 120, "max_clip_frames": 120},
                effective_free_info=(9 * GIB, 24 * GIB),
                min_inference_bytes=min_inf,
                probe_telemetry=False,
            )
            self.assertEqual(high["risk"], "high_risk")
            self.assertLess(high["headroom_bytes"], 0)

    def test_vae_chunking_reduces_safety_margin_and_improves_fit(self):
        prompt = {"1": {"class_type": "H3C_Timeline", "inputs": {}}}
        known_est = vram_fit.PromptVramEstimate(True, True, 10 * GIB, False, "known video loaders")
        min_inf = int(1.5 * GIB)

        with mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=known_est):
            # 16 GiB free: tight without VAE chunking (needs 17.5 GiB), safe with VAE chunking (needs 15.5 GiB)
            before = vram_fit.estimate_render_vram(
                prompt=prompt,
                workload={"step_count": 1, "total_frames": 56, "max_clip_frames": 56, "vae_chunking": False},
                effective_free_info=(16 * GIB, 24 * GIB),
                min_inference_bytes=min_inf,
                probe_telemetry=False,
            )
            after = vram_fit.estimate_render_vram(
                prompt=prompt,
                workload={"step_count": 1, "total_frames": 56, "max_clip_frames": 56, "vae_chunking": True},
                effective_free_info=(16 * GIB, 24 * GIB),
                min_inference_bytes=min_inf,
                probe_telemetry=False,
            )
            self.assertEqual(before["risk"], "tight")
            self.assertEqual(after["risk"], "safe")
            self.assertLess(after["safety_margin_bytes"], before["safety_margin_bytes"])

    def test_unrecognized_custom_loader_returns_live_vram_and_unknown_risk(self):
        prompt = {
            "1": {"class_type": "CustomUnrecognizedModelLoader", "inputs": {"model": "foo.gguf"}},
            "2": {"class_type": "KSampler", "inputs": {"model": ["1", 0]}},
        }
        result = vram_fit.estimate_render_vram(
            prompt=prompt,
            effective_free_info=(18 * GIB, 24 * GIB),
            raw_free_bytes=18 * GIB,
            probe_telemetry=False,
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["telemetry_available"])
        self.assertEqual(result["free_vram_bytes"], 18 * GIB)
        self.assertEqual(result["total_vram_bytes"], 24 * GIB)
        self.assertTrue(result["estimate_unknown"])
        self.assertIsNone(result["estimated_peak_vram_bytes"])
        self.assertEqual(result["risk"], "unknown")
        self.assertIn("CustomUnrecognizedModelLoader", result["estimate_reason"])
        self.assertIsNone(result["estimated_duration_ms"])

    def test_duration_overflow_returns_none_and_min_22f_suppresses_lower_clip_duration(self):
        prompt = {"1": {"class_type": "H3C_Timeline", "inputs": {}}}
        known_est = vram_fit.PromptVramEstimate(True, True, 10 * GIB, False, "known video loaders")
        min_inf = vram_fit.DEFAULT_MIN_INFERENCE_BYTES

        with mock.patch.object(vram_fit, "estimate_prompt_vram", return_value=known_est):
            res = vram_fit.estimate_render_vram(
                prompt=prompt,
                workload={"step_count": 2, "total_frames": 44, "max_clip_frames": 22},
                timing={"ms_per_step": 1e308, "total_steps": 100},
                effective_free_info=(12 * GIB, 24 * GIB),
                min_inference_bytes=min_inf,
                probe_telemetry=False,
            )
            self.assertIsNone(res["estimated_duration_ms"])
            self.assertEqual(res["risk"], "tight")
            mit_by_id = {m["id"]: m for m in res["mitigations"]}
            self.assertNotIn("lower_clip_duration", mit_by_id)
            self.assertIn("enable_vae_chunking", mit_by_id)
            self.assertFalse(mit_by_id["enable_vae_chunking"]["actionable"])


class _FakeWebResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status = status


class _FakeRequest:
    def __init__(self, payload, *, raise_json=False):
        self._payload = payload
        self._raise_json = raise_json

    async def json(self):
        if self._raise_json:
            raise ValueError("invalid json")
        return self._payload


class VramRouteHandlersTest(unittest.TestCase):
    def _load_routes_with_stubs(self):
        import asyncio
        import json as _json

        saved = {}
        stub_names = [
            "aiohttp",
            "aiohttp.web",
            "h3_continuity.routes",
            "h3_continuity.diagnostics",
            "h3_continuity.story_vram",
        ]
        for name in stub_names:
            saved[name] = sys.modules.get(name)

        def _restore():
            for name, old in saved.items():
                if old is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = old

        self.addCleanup(_restore)

        fake_web = types.ModuleType("aiohttp.web")
        fake_web.json_response = lambda data, status=200, **kw: _FakeWebResponse(data, status=status)
        fake_aiohttp = types.ModuleType("aiohttp")
        fake_aiohttp.web = fake_web
        sys.modules["aiohttp"] = fake_aiohttp
        sys.modules["aiohttp.web"] = fake_web

        # Load real diagnostics.redact_text for redaction verification
        diag_spec = importlib.util.spec_from_file_location(
            "h3_continuity.diagnostics", REPO_ROOT / "h3_continuity" / "diagnostics.py"
        )
        diag_mod = importlib.util.module_from_spec(diag_spec)
        sys.modules["h3_continuity.diagnostics"] = diag_mod
        diag_spec.loader.exec_module(diag_mod)

        # Build a lightweight namespace with the exact route handler code from routes.py
        routes_src = (REPO_ROOT / "h3_continuity" / "routes.py").read_text(encoding="utf-8")
        import ast

        tree = ast.parse(routes_src)
        target_fns = {"_vram_estimate_sync", "timeline_vram_estimate", "timeline_vram_release_llm"}
        selected = [
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in target_fns
        ]
        mod_ast = ast.Module(body=selected, type_ignores=[])
        ast.fix_missing_locations(mod_ast)

        story_vram_stub = types.SimpleNamespace(
            get_resident=lambda: None,
            release_if_needed=mock.AsyncMock(return_value=True),
        )

        async def _object(request):
            try:
                data = await request.json()
            except Exception:
                return None
            return data if isinstance(data, dict) else None

        async def _run(_executor, fn, *args):
            return fn(*args)

        ns = {
            "web": fake_web,
            "vram_fit": vram_fit,
            "story_vram": story_vram_stub,
            "diagnostics": diag_mod,
            "logger": mock.Mock(),
            "_FAST_EXECUTOR": None,
            "_object": _object,
            "_run": _run,
            "json": _json,
        }
        exec(compile(mod_ast, str(REPO_ROOT / "h3_continuity" / "routes.py"), "exec"), ns)
        return ns, story_vram_stub, asyncio

    def test_timeline_vram_estimate_http_400_200_and_degraded_fallback(self):
        ns, _story_vram, asyncio = self._load_routes_with_stubs()
        handler = ns["timeline_vram_estimate"]

        # 400 on non-object JSON body
        res_bad = asyncio.run(handler(_FakeRequest(["not", "a", "dict"])))
        self.assertEqual(res_bad.status, 400)
        self.assertFalse(res_bad.data["ok"])

        # 400 on invalid JSON
        res_invalid = asyncio.run(handler(_FakeRequest(None, raise_json=True)))
        self.assertEqual(res_invalid.status, 400)
        self.assertFalse(res_invalid.data["ok"])

        # 400 on ValueError from _vram_estimate_sync
        with mock.patch.dict(ns, {"_vram_estimate_sync": mock.Mock(side_effect=ValueError("bad workload"))}):
            res_val = asyncio.run(handler(_FakeRequest({"workload": {}})))
            self.assertEqual(res_val.status, 400)
            self.assertIn("bad workload", res_val.data["error"])

        # 200 success
        with mock.patch.object(vram_fit, "estimate_render_vram", return_value={"ok": True, "risk": "safe"}):
            res_ok = asyncio.run(handler(_FakeRequest({"workload": {"step_count": 1}})))
            self.assertEqual(res_ok.status, 200)
            self.assertTrue(res_ok.data["ok"])
            self.assertEqual(res_ok.data["risk"], "safe")

        # 200 degraded fallback on unexpected exception
        with mock.patch.dict(ns, {"_vram_estimate_sync": mock.Mock(side_effect=RuntimeError("CUDA driver crash"))}):
            res_deg = asyncio.run(handler(_FakeRequest({"workload": {}})))
            self.assertEqual(res_deg.status, 200)
            self.assertTrue(res_deg.data["ok"])
            self.assertFalse(res_deg.data["telemetry_available"])
            self.assertEqual(res_deg.data["risk"], "unknown")
            self.assertEqual(res_deg.data["minimum_inference_bytes"], vram_fit.DEFAULT_MIN_INFERENCE_BYTES)

    def test_timeline_vram_release_llm_200_and_500_redacted(self):
        ns, story_vram_stub, asyncio = self._load_routes_with_stubs()
        handler = ns["timeline_vram_release_llm"]

        # 200 success
        res_ok = asyncio.run(handler(_FakeRequest({})))
        self.assertEqual(res_ok.status, 200)
        self.assertTrue(res_ok.data["ok"])
        self.assertTrue(res_ok.data["released"])
        self.assertFalse(res_ok.data["local_llm_resident"])

        # 500 failure redacts secrets
        story_vram_stub.release_if_needed = mock.AsyncMock(
            side_effect=RuntimeError("HTTP error with Authorization: Bearer sk-supersecret123456")
        )
        res_err = asyncio.run(handler(_FakeRequest({})))
        self.assertEqual(res_err.status, 500)
        self.assertFalse(res_err.data["ok"])
        self.assertFalse(res_err.data["released"])
        self.assertNotIn("sk-supersecret123456", res_err.data["error"])


if __name__ == "__main__":
    unittest.main()
