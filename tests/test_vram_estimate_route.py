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


if __name__ == "__main__":
    unittest.main()
