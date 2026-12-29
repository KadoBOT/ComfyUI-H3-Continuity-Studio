"""Unit tests for h3_continuity.vram_fit GPU telemetry, prompt graph estimation, and fit decisions."""

import sys
import types
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.memory_management as memory_management  # noqa: E402
import comfy.model_management as model_management  # noqa: E402
import folder_paths  # noqa: E402
import torch  # noqa: E402

from h3_continuity import minimax_image_nodes, vram_fit  # noqa: E402

GIB = 1024 ** 3


class _FakeDevice:
    def __init__(self, dev_type="cuda", index=0):
        self.type = dev_type
        self.index = index

    def __eq__(self, other):
        return (
            isinstance(other, _FakeDevice)
            and self.type == other.type
            and self.index == other.index
        )


class _FakePatcher:
    def __init__(self, dynamic=False):
        self._dynamic = dynamic

    def is_dynamic(self):
        return self._dynamic


class _FakeLoadedModel:
    def __init__(self, loaded_bytes, *, dynamic=False, device=None, alive=True):
        self._loaded_bytes = loaded_bytes
        self.device = device
        self.model = _FakePatcher(dynamic=dynamic) if alive else None

    def model_loaded_memory(self):
        return self._loaded_bytes


def _patch_model_files(sizes_by_name):
    """Patch folder_paths.get_full_path and os.path.getsize for synthetic model filenames."""
    def fake_get_full_path(folder, filename):
        if (folder, filename) in sizes_by_name:
            return f"/fake/{folder}/{filename}"
        if filename in sizes_by_name:
            return f"/fake/{folder}/{filename}"
        return None

    def fake_getsize(path):
        parts = path.split("/")
        folder = parts[-2]
        filename = parts[-1]
        if (folder, filename) in sizes_by_name:
            return sizes_by_name[(folder, filename)]
        if filename in sizes_by_name:
            return sizes_by_name[filename]
        raise FileNotFoundError(path)

    return (
        mock.patch.object(folder_paths, "get_full_path", side_effect=fake_get_full_path),
        mock.patch("os.path.getsize", side_effect=fake_getsize),
    )


class TestVramTelemetry(unittest.TestCase):
    def test_effective_free_vram_sums_comfy_free_aimdo_and_non_dynamic_models(self):
        dev = _FakeDevice("cuda", 0)
        other_dev = _FakeDevice("cuda", 1)
        loaded = [
            _FakeLoadedModel(4 * GIB, dynamic=True, device=dev),
            _FakeLoadedModel(3 * GIB, dynamic=False, device=dev),
            _FakeLoadedModel(5 * GIB, dynamic=False, device=dev, alive=False),
            _FakeLoadedModel(2 * GIB, dynamic=False, device=other_dev),
        ]
        vbars_mock = mock.Mock(return_value=6 * GIB)
        fake_aimdo = types.ModuleType("comfy_aimdo")
        fake_vbar = types.ModuleType("comfy_aimdo.model_vbar")
        fake_vbar.vbars_analyze = vbars_mock
        fake_aimdo.model_vbar = fake_vbar

        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "get_total_memory", return_value=24 * GIB),
            mock.patch.object(model_management, "get_free_memory", return_value=8 * GIB),
            mock.patch.object(model_management, "current_loaded_models", loaded),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(
                sys.modules,
                {
                    "comfy_aimdo": fake_aimdo,
                    "comfy_aimdo.model_vbar": fake_vbar,
                },
            ),
        ):
            result = vram_fit.effective_free_vram()

        self.assertEqual(result, (17 * GIB, 24 * GIB))
        vbars_mock.assert_called_once_with(0)

    def test_device_normalization_unindexed_cuda_string_and_nonzero_current_device(self):
        loaded = [
            _FakeLoadedModel(3 * GIB, dynamic=False, device=torch.device("cuda:0")),
            _FakeLoadedModel(4 * GIB, dynamic=False, device=torch.device("cuda:1")),
        ]
        vbars_mock = mock.Mock(return_value=2 * GIB)
        fake_aimdo = types.ModuleType("comfy_aimdo")
        fake_vbar = types.ModuleType("comfy_aimdo.model_vbar")
        fake_vbar.vbars_analyze = vbars_mock
        fake_aimdo.model_vbar = fake_vbar

        # Unindexed torch.device("cuda") and "cuda" resolve to cuda:0 when CUDA is unavailable (fallback 0)
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_total_memory", return_value=24 * GIB),
            mock.patch.object(model_management, "get_free_memory", return_value=5 * GIB),
            mock.patch.object(model_management, "current_loaded_models", loaded),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(sys.modules, {"comfy_aimdo": fake_aimdo, "comfy_aimdo.model_vbar": fake_vbar}),
        ):
            self.assertEqual(vram_fit.effective_free_vram(torch.device("cuda")), (10 * GIB, 24 * GIB))
            self.assertEqual(vram_fit.effective_free_vram("cuda"), (10 * GIB, 24 * GIB))
            self.assertEqual(vbars_mock.call_args_list, [mock.call(0), mock.call(0)])

        # Reverse: cuda:0 matches unindexed torch.device("cuda") in current_loaded_models and comfy_has_loaded_models
        vbars_mock.reset_mock()
        vbars_mock.return_value = 0
        loaded_unindexed = [_FakeLoadedModel(3 * GIB, dynamic=False, device=torch.device("cuda"))]
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_total_memory", return_value=24 * GIB),
            mock.patch.object(model_management, "get_free_memory", return_value=5 * GIB),
            mock.patch.object(model_management, "current_loaded_models", loaded_unindexed),
            mock.patch.object(memory_management, "aimdo_enabled", False),
        ):
            self.assertEqual(vram_fit.effective_free_vram(torch.device("cuda:0")), (8 * GIB, 24 * GIB))
            self.assertTrue(vram_fit.comfy_has_loaded_models(torch.device("cuda:0")))
            self.assertFalse(vram_fit.comfy_has_loaded_models(torch.device("cuda:1")))

        # --cuda-device 1: torch.cuda.is_available()==True and current_device()==1
        vbars_mock.reset_mock()
        vbars_mock.return_value = 2 * GIB
        with (
            mock.patch.object(torch.cuda, "is_available", return_value=True),
            mock.patch.object(torch.cuda, "current_device", return_value=1),
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_total_memory", return_value=24 * GIB),
            mock.patch.object(model_management, "get_free_memory", return_value=5 * GIB),
            mock.patch.object(model_management, "current_loaded_models", loaded),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(sys.modules, {"comfy_aimdo": fake_aimdo, "comfy_aimdo.model_vbar": fake_vbar}),
        ):
            # 5 GiB free + 2 GiB Aimdo + 4 GiB cuda:1 model = 11 GiB (skips 3 GiB cuda:0 model)
            self.assertEqual(vram_fit.effective_free_vram(torch.device("cuda")), (11 * GIB, 24 * GIB))
            vbars_mock.assert_called_once_with(1)
            self.assertTrue(vram_fit.comfy_has_loaded_models(torch.device("cuda")))

    def test_effective_free_vram_clamps_to_total_and_handles_missing_aimdo_and_cpu_mode(self):
        dev = _FakeDevice("cuda", 0)
        loaded = [_FakeLoadedModel(10 * GIB, dynamic=False, device=dev)]

        # Clamping + missing comfy_aimdo (ImportError when module mapped to None in sys.modules)
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "get_total_memory", return_value=24 * GIB),
            mock.patch.object(model_management, "get_free_memory", return_value=20 * GIB),
            mock.patch.object(model_management, "current_loaded_models", loaded),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(
                sys.modules,
                {
                    "comfy_aimdo": None,
                    "comfy_aimdo.model_vbar": None,
                },
            ),
        ):
            self.assertEqual(vram_fit.effective_free_vram(), (24 * GIB, 24 * GIB))

        # cpu_mode()=True -> None
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=True),
            mock.patch.object(model_management, "mps_mode", return_value=False),
        ):
            self.assertIsNone(vram_fit.effective_free_vram())

        # mps_mode()=True -> None
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=True),
        ):
            self.assertIsNone(vram_fit.effective_free_vram())

    def test_raw_free_vram_reads_driver_mem_get_info_not_pytorch_allocator(self):
        dev = _FakeDevice("cuda", 0)

        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "get_free_memory", return_value=10 * GIB),
            mock.patch.object(torch.cuda, "mem_get_info", return_value=(1 * GIB, 24 * GIB)),
        ):
            self.assertEqual(vram_fit.raw_free_vram(), 1 * GIB)

        with (
            mock.patch.object(model_management, "cpu_mode", return_value=True),
            mock.patch.object(model_management, "mps_mode", return_value=False),
        ):
            self.assertIsNone(vram_fit.raw_free_vram())

        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(torch.cuda, "mem_get_info", side_effect=RuntimeError("CUDA error")),
        ):
            self.assertIsNone(vram_fit.raw_free_vram())

    def test_comfy_has_loaded_models_detects_aimdo_vbars_or_loaded_models(self):
        dev = _FakeDevice("cuda", 0)
        fake_aimdo = types.ModuleType("comfy_aimdo")
        fake_vbar = types.ModuleType("comfy_aimdo.model_vbar")
        fake_aimdo.model_vbar = fake_vbar

        # Empty: vbars=0 and current_loaded_models=[]
        fake_vbar.vbars_analyze = mock.Mock(return_value=0)
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "current_loaded_models", []),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(
                sys.modules,
                {
                    "comfy_aimdo": fake_aimdo,
                    "comfy_aimdo.model_vbar": fake_vbar,
                },
            ),
        ):
            self.assertFalse(vram_fit.comfy_has_loaded_models())

        # Aimdo VBARs > 0
        fake_vbar.vbars_analyze = mock.Mock(return_value=2 * GIB)
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "current_loaded_models", []),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(
                sys.modules,
                {
                    "comfy_aimdo": fake_aimdo,
                    "comfy_aimdo.model_vbar": fake_vbar,
                },
            ),
        ):
            self.assertTrue(vram_fit.comfy_has_loaded_models())

        # Static loaded model > 0 with vbars=0
        fake_vbar.vbars_analyze = mock.Mock(return_value=0)
        loaded = [_FakeLoadedModel(3 * GIB, dynamic=False, device=dev)]
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "current_loaded_models", loaded),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(
                sys.modules,
                {
                    "comfy_aimdo": fake_aimdo,
                    "comfy_aimdo.model_vbar": fake_vbar,
                },
            ),
        ):
            self.assertTrue(vram_fit.comfy_has_loaded_models())

        # cpu_mode()=True -> False
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=True),
            mock.patch.object(model_management, "mps_mode", return_value=False),
        ):
            self.assertFalse(vram_fit.comfy_has_loaded_models())

    def test_comfy_has_loaded_models_fails_closed_and_logs_on_probe_errors(self):
        dev = _FakeDevice("cuda", 0)
        fake_aimdo = types.ModuleType("comfy_aimdo")
        fake_vbar = types.ModuleType("comfy_aimdo.model_vbar")
        fake_vbar.vbars_analyze = mock.Mock(side_effect=RuntimeError("aimdo probe failed"))
        fake_aimdo.model_vbar = fake_vbar

        # 1. Aimdo VBAR probe raises -> returns True and logs WARNING
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "current_loaded_models", []),
            mock.patch.object(memory_management, "aimdo_enabled", True),
            mock.patch.dict(sys.modules, {"comfy_aimdo": fake_aimdo, "comfy_aimdo.model_vbar": fake_vbar}),
            self.assertLogs(vram_fit._log, level="WARNING") as logs_aimdo,
        ):
            self.assertTrue(vram_fit.comfy_has_loaded_models())
        self.assertTrue(any("aimdo probe failed" in line for line in logs_aimdo.output))

        # 2. current_loaded_models inspection raises -> returns True and logs WARNING
        broken_lm = mock.Mock(device=dev, model=_FakePatcher(dynamic=False))
        broken_lm.model_loaded_memory.side_effect = RuntimeError("loaded memory boom")
        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "current_loaded_models", [broken_lm]),
            mock.patch.object(memory_management, "aimdo_enabled", False),
            self.assertLogs(vram_fit._log, level="WARNING") as logs_lm,
        ):
            self.assertTrue(vram_fit.comfy_has_loaded_models())
        self.assertTrue(any("loaded memory boom" in line for line in logs_lm.output))

    def test_telemetry_fallbacks_emit_diagnostic_logs(self):
        dev = _FakeDevice("cuda", 0)

        with (
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
            mock.patch.object(model_management, "get_torch_device", return_value=dev),
            mock.patch.object(model_management, "get_total_memory", side_effect=RuntimeError("nvml error")),
            self.assertLogs(vram_fit._log, level="WARNING") as logs_eff,
        ):
            self.assertIsNone(vram_fit.effective_free_vram())
        self.assertTrue(any("nvml error" in line for line in logs_eff.output))

        with (
            mock.patch.object(model_management, "cpu_mode", side_effect=RuntimeError("mode error")),
            self.assertLogs(vram_fit._log, level="DEBUG") as logs_mode,
        ):
            self.assertFalse(vram_fit._is_cpu_or_mps_mode())
        self.assertTrue(any("mode error" in line for line in logs_mode.output))

        with (
            mock.patch.object(model_management, "minimum_inference_memory", side_effect=RuntimeError("min mem error")),
            self.assertLogs(vram_fit._log, level="DEBUG") as logs_min,
        ):
            self.assertEqual(vram_fit._minimum_inference_bytes(), vram_fit._DEFAULT_MIN_INFERENCE_BYTES)
        self.assertTrue(any("min mem error" in line for line in logs_min.output))

        with (
            mock.patch.object(folder_paths, "get_full_path", side_effect=RuntimeError("folder error")),
            self.assertLogs(vram_fit._log, level="DEBUG") as logs_path,
        ):
            self.assertIsNone(vram_fit._resolve_model_size("a.safetensors", ("diffusion_models",)))
        self.assertTrue(any("folder error" in line for line in logs_path.output))

        with (
            mock.patch.object(minimax_image_nodes, "enhancers", side_effect=RuntimeError("enhancer error")),
            self.assertLogs(vram_fit._log, level="DEBUG") as logs_enh,
        ):
            self.assertEqual(vram_fit._minimax_enhancers(), [])
        self.assertTrue(any("enhancer error" in line for line in logs_enh.output))


class TestEstimatePromptVram(unittest.TestCase):
    def test_estimate_non_gpu_and_internal_control_prompts(self):
        self.assertEqual(
            vram_fit.estimate_prompt_vram({}),
            vram_fit.PromptVramEstimate(False, False, 0, False, "empty prompt"),
        )
        self.assertEqual(
            vram_fit.estimate_prompt_vram(None),
            vram_fit.PromptVramEstimate(False, False, 0, False, "empty prompt"),
        )

        story_turn = {"h3c_turn": {"class_type": "H3C_StoryTurn", "inputs": {"write": "abc"}}}
        est_turn = vram_fit.estimate_prompt_vram(story_turn)
        self.assertEqual(
            est_turn,
            vram_fit.PromptVramEstimate(False, False, 0, False, "internal vram control"),
        )

        release_gate = {"h3c_release": {"class_type": "H3C_ReleaseLocalAI", "inputs": {"release_id": "r1"}}}
        est_rel = vram_fit.estimate_prompt_vram(release_gate)
        self.assertEqual(
            est_rel,
            vram_fit.PromptVramEstimate(False, False, 0, False, "internal vram control"),
        )

        cpu_graph = {
            "1": {"class_type": "PrimitiveString", "inputs": {"value": "hello"}},
            "2": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
            "3": {"class_type": "PreviewAny", "inputs": {"source": ["1", 0]}},
        }
        est_cpu = vram_fit.estimate_prompt_vram(cpu_graph)
        self.assertEqual(
            est_cpu,
            vram_fit.PromptVramEstimate(False, False, 0, False, "no GPU nodes"),
        )

    def test_estimate_standard_image_workflow_and_dtype_factors(self):
        sizes = {
            "flux_dev.safetensors": 10 * GIB,
            "flux_w4a8.safetensors": 8 * GIB,
            "clip_l.safetensors": 4 * GIB,
            "t5xxl.safetensors": 9 * GIB,
            "ae.safetensors": 1 * GIB,
            "style.safetensors": int(0.5 * GIB),
        }
        p_path, p_size = _patch_model_files(sizes)
        with p_path, p_size:
            graph = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux_dev.safetensors", "weight_dtype": "default"}},
                "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip_l.safetensors", "device": "default"}},
                "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
                "4": {
                    "class_type": "LoraLoader",
                    "inputs": {
                        "model": ["1", 0],
                        "clip": ["2", 0],
                        "lora_name": "style.safetensors",
                        "strength_model": 1.0,
                        "strength_clip": 1.0,
                    },
                },
                "5": {"class_type": "KSampler", "inputs": {"model": ["4", 0]}},
            }
            est = vram_fit.estimate_prompt_vram(graph)
            self.assertTrue(est.needs_gpu)
            self.assertFalse(est.is_video)
            self.assertFalse(est.unknown)
            self.assertEqual(est.peak_stage_bytes, int(10.5 * GIB))

            # CLIPLoader(device="cpu") contributes 0 bytes; disabled LoRAs contribute 0 bytes
            graph_cpu_clip = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux_dev.safetensors"}},
                "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "t5xxl.safetensors", "device": "cpu"}},
                "3": {
                    "class_type": "LoraLoader",
                    "inputs": {"lora_name": "None", "strength_model": 1.0, "strength_clip": 1.0},
                },
                "4": {
                    "class_type": "LoraLoader",
                    "inputs": {"lora_name": "style.safetensors", "strength_model": 0.0, "strength_clip": 0.0},
                },
                "5": {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"lora_name": "style.safetensors", "strength_model": 0},
                },
            }
            est_cpu_clip = vram_fit.estimate_prompt_vram(graph_cpu_clip)
            self.assertFalse(est_cpu_clip.unknown)
            self.assertEqual(est_cpu_clip.peak_stage_bytes, 10 * GIB)

            # DualCLIPLoader sums clip_name1 + clip_name2 (4 + 9 = 13 GiB > 10 GiB unet)
            graph_dual_clip = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux_dev.safetensors"}},
                "2": {
                    "class_type": "DualCLIPLoader",
                    "inputs": {"clip_name1": "clip_l.safetensors", "clip_name2": "t5xxl.safetensors"},
                },
            }
            est_dual = vram_fit.estimate_prompt_vram(graph_dual_clip)
            self.assertFalse(est_dual.unknown)
            self.assertEqual(est_dual.peak_stage_bytes, 13 * GIB)

            # UNETLoader(weight_dtype="fp32") applies 2.0x
            graph_fp32 = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux_dev.safetensors", "weight_dtype": "fp32"}},
            }
            est_fp32 = vram_fit.estimate_prompt_vram(graph_fp32)
            self.assertFalse(est_fp32.unknown)
            self.assertEqual(est_fp32.peak_stage_bytes, 20 * GIB)

            # UNETLoader filename containing "w4a8" applies 1.25x (8 * 1.25 = 10 GiB)
            graph_quant = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux_w4a8.safetensors"}},
            }
            est_quant = vram_fit.estimate_prompt_vram(graph_quant)
            self.assertFalse(est_quant.unknown)
            self.assertEqual(est_quant.peak_stage_bytes, 10 * GIB)

    def test_estimate_all_remaining_known_loaders_and_output_node_reachability(self):
        sizes = {
            "ckpt.safetensors": 7 * GIB,
            "c1.safetensors": 2 * GIB,
            "c2.safetensors": 3 * GIB,
            "c3.safetensors": 4 * GIB,
            "c4.safetensors": 1 * GIB,
            "cn.safetensors": 2 * GIB,
            "unet.safetensors": 6 * GIB,
            "cv.safetensors": 5 * GIB,
            "up.pth": 9 * GIB,
        }
        p_path, p_size = _patch_model_files(sizes)
        with p_path, p_size:
            est_ckpt = vram_fit.estimate_prompt_vram(
                {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "ckpt.safetensors"}}}
            )
            self.assertEqual((est_ckpt.unknown, est_ckpt.peak_stage_bytes), (False, 7 * GIB))

            est_triple = vram_fit.estimate_prompt_vram(
                {
                    "1": {
                        "class_type": "TripleCLIPLoader",
                        "inputs": {
                            "clip_name1": "c1.safetensors",
                            "clip_name2": "c2.safetensors",
                            "clip_name3": "c3.safetensors",
                        },
                    }
                }
            )
            self.assertEqual((est_triple.unknown, est_triple.peak_stage_bytes), (False, 9 * GIB))

            est_quad = vram_fit.estimate_prompt_vram(
                {
                    "1": {
                        "class_type": "QuadrupleCLIPLoader",
                        "inputs": {
                            "clip_name1": "c1.safetensors",
                            "clip_name2": "c2.safetensors",
                            "clip_name3": "c3.safetensors",
                            "clip_name4": "c4.safetensors",
                        },
                    }
                }
            )
            self.assertEqual((est_quad.unknown, est_quad.peak_stage_bytes), (False, 10 * GIB))

            # ControlNet adds to unet stage (6 + 2 = 8 GiB); CLIPVision & UpscaleModel tracked in clip/other
            est_cn = vram_fit.estimate_prompt_vram(
                {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "unet.safetensors"}},
                    "2": {"class_type": "ControlNetLoader", "inputs": {"control_net_name": "cn.safetensors"}},
                    "3": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": "cv.safetensors"}},
                }
            )
            self.assertEqual((est_cn.unknown, est_cn.peak_stage_bytes), (False, 8 * GIB))

            est_up = vram_fit.estimate_prompt_vram(
                {"1": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "up.pth"}}}
            )
            self.assertEqual((est_up.unknown, est_up.peak_stage_bytes), (False, 9 * GIB))

            # Automatic OUTPUT_NODE reachability ignores unreachable custom GGUF branch
            graph_with_save = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "unet.safetensors"}},
                "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
                "3": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "unused.gguf"}},
            }
            est_save = vram_fit.estimate_prompt_vram(graph_with_save)
            self.assertEqual((est_save.unknown, est_save.peak_stage_bytes), (False, 6 * GIB))

    def test_estimate_h3c_still_generators_and_video_classification(self):
        sizes = {
            "ph3_diff.safetensors": 11 * GIB,
            "ph3_te.safetensors": 7 * GIB,
            "ph3_vae.safetensors": 1 * GIB,
            "up.safetensors": 13 * GIB,
            "mm_diff.safetensors": 12 * GIB,
            "mm_te.safetensors": 15 * GIB,
            "mm_vae.safetensors": 1 * GIB,
            "qwen3.5_9b_w4a8_gptq.safetensors": 6 * GIB,
            "vid_unet.safetensors": 14 * GIB,
        }
        p_path, p_size = _patch_model_files(sizes)
        with p_path, p_size:
            ph3_graph = {
                "1": {
                    "class_type": "H3C_PH3ImageStill",
                    "inputs": {
                        "diffusion_model": "ph3_diff.safetensors",
                        "text_encoder": "ph3_te.safetensors",
                        "vae": "ph3_vae.safetensors",
                        "prompt_upsampler": "up.safetensors",
                    },
                }
            }
            est_ph3 = vram_fit.estimate_prompt_vram(ph3_graph)
            self.assertTrue(est_ph3.needs_gpu)
            self.assertFalse(est_ph3.is_video)
            self.assertFalse(est_ph3.unknown)
            self.assertEqual(est_ph3.peak_stage_bytes, 13 * GIB)

            ph3_lora = {
                "1": {
                    "class_type": "H3C_PH3ImageStill",
                    "inputs": {
                        "diffusion_model": "ph3_diff.safetensors",
                        "text_encoder": "ph3_te.safetensors",
                        "vae": "ph3_vae.safetensors",
                        "prompt_upsampler": "off",
                        "lora_stack": ["9", 0],
                    },
                }
            }
            self.assertTrue(vram_fit.estimate_prompt_vram(ph3_lora).unknown)

            mm_graph = {
                "1": {
                    "class_type": "H3C_MiniMaxH3ImageStill",
                    "inputs": {
                        "diffusion_model": "mm_diff.safetensors",
                        "text_encoder": "mm_te.safetensors",
                        "vae": "mm_vae.safetensors",
                        "prompt_enhancer": "auto",
                    },
                }
            }
            with mock.patch.object(
                minimax_image_nodes,
                "enhancers",
                return_value=["qwen3.5_9b_w4a8_gptq.safetensors"],
            ) as mock_enhancers:
                est_mm = vram_fit.estimate_prompt_vram(mm_graph)
            mock_enhancers.assert_called_once()
            self.assertTrue(est_mm.needs_gpu)
            self.assertFalse(est_mm.is_video)
            self.assertFalse(est_mm.unknown)
            self.assertEqual(est_mm.peak_stage_bytes, 15 * GIB)

            mm_lora = {
                "1": {
                    "class_type": "H3C_MiniMaxH3ImageStill",
                    "inputs": {
                        "diffusion_model": "mm_diff.safetensors",
                        "text_encoder": "mm_te.safetensors",
                        "vae": "mm_vae.safetensors",
                        "lora_stack": ["9", 0],
                    },
                }
            }
            self.assertTrue(vram_fit.estimate_prompt_vram(mm_lora).unknown)

            for vid_type in ("H3C_Timeline", "MiniMaxH3ImageToVideo", "EmptyLatentVideo", "WanImageToVideo"):
                vid_graph = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                    "2": {"class_type": vid_type, "inputs": {"model": ["1", 0]}},
                }
                est_vid = vram_fit.estimate_prompt_vram(vid_graph)
                self.assertTrue(est_vid.needs_gpu, vid_type)
                self.assertTrue(est_vid.is_video, vid_type)
                self.assertFalse(est_vid.unknown, vid_type)
                self.assertEqual(est_vid.peak_stage_bytes, 14 * GIB, vid_type)

    def test_estimate_conservative_unknown_and_partial_execution_targets(self):
        sizes = {"small.safetensors": 4 * GIB}
        p_path, p_size = _patch_model_files(sizes)
        with p_path, p_size:
            unknown_graphs = [
                {"1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "m.gguf"}}},
                {"1": {"class_type": "NunchakuFluxDiTLoader", "inputs": {"model_path": "m"}}},
                {"1": {"class_type": "MyCustomLoader", "inputs": {"name": "x"}}},
                {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": ["2", 0]}}},
                {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "missing_on_disk.safetensors"}}},
                {"1": {"class_type": "KSampler", "inputs": {"steps": 20}}},
            ]
            for g in unknown_graphs:
                est = vram_fit.estimate_prompt_vram(g)
                self.assertTrue(est.needs_gpu, g)
                self.assertTrue(est.unknown, g)

            branched = {
                "u1": {"class_type": "UNETLoader", "inputs": {"unet_name": "small.safetensors"}},
                "out1": {"class_type": "KSampler", "inputs": {"model": ["u1", 0]}},
                "u2": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "m.gguf"}},
                "out2": {"class_type": "KSampler", "inputs": {"model": ["u2", 0]}},
            }
            est_branch = vram_fit.estimate_prompt_vram(branched, partial_execution_targets=["out1"])
            self.assertTrue(est_branch.needs_gpu)
            self.assertFalse(est_branch.unknown)
            self.assertEqual(est_branch.peak_stage_bytes, 4 * GIB)

    def test_estimate_handles_cyclic_and_malformed_links_and_empty_auto_enhancer(self):
        sizes = {
            "mm_diff.safetensors": 12 * GIB,
            "mm_te.safetensors": 8 * GIB,
            "mm_vae.safetensors": 1 * GIB,
        }
        p_path, p_size = _patch_model_files(sizes)
        with p_path, p_size:
            cyclic_and_malformed = {
                "1": {
                    "class_type": "H3C_MiniMaxH3ImageStill",
                    "inputs": {
                        "diffusion_model": "mm_diff.safetensors",
                        "text_encoder": "mm_te.safetensors",
                        "vae": "mm_vae.safetensors",
                        "prompt_enhancer": "auto",
                        "self_loop": ["1", 0],
                        "cycle_link": ["2", 0],
                        "bad_non_str": [1, 0],
                        "dangling": ["999", 0],
                    },
                },
                "2": {
                    "class_type": "PrimitiveString",
                    "inputs": {
                        "back": ["1", 0],
                        "bad_bool": ["1", True],
                    },
                },
            }
            with mock.patch.object(minimax_image_nodes, "enhancers", return_value=[]):
                est = vram_fit.estimate_prompt_vram(cyclic_and_malformed, partial_execution_targets=["1"])

            self.assertTrue(est.needs_gpu)
            self.assertFalse(est.is_video)
            self.assertFalse(est.unknown)
            self.assertEqual(est.peak_stage_bytes, 12 * GIB)


class TestShouldUnloadLocalLlm(unittest.TestCase):
    def test_should_unload_local_llm_decision_matrix_and_boundaries(self):
        img_10g = vram_fit.PromptVramEstimate(True, False, 10 * GIB, False, "image")
        vid_14g = vram_fit.PromptVramEstimate(True, True, 14 * GIB, False, "video")
        unknown_est = vram_fit.PromptVramEstimate(True, False, 0, True, "unrecognized loader: UnetLoaderGGUF")
        cpu_est = vram_fit.PromptVramEstimate(False, False, 0, False, "no GPU nodes")
        min_inf = int(1.5 * GIB)

        # 24 GiB free + 10 GiB image + 1.5 GiB min_inf + 4 GiB margin = 15.5 GiB -> fit
        unload, reason = vram_fit.should_unload_local_llm(
            None, estimate=img_10g, effective_free=24 * GIB, min_inference=min_inf
        )
        self.assertFalse(unload)
        self.assertTrue(reason.startswith("fit ("), reason)

        # 24 GiB free + 14 GiB video + 1.5 GiB min_inf + 6 GiB margin = 21.5 GiB -> fit
        unload, reason = vram_fit.should_unload_local_llm(
            None, estimate=vid_14g, effective_free=24 * GIB, min_inference=min_inf
        )
        self.assertFalse(unload)
        self.assertTrue(reason.startswith("fit ("), reason)

        # 18 GiB free + 14 GiB video + 1.5 GiB min_inf + 6 GiB margin = 21.5 GiB -> unload
        unload, reason = vram_fit.should_unload_local_llm(
            None, estimate=vid_14g, effective_free=18 * GIB, min_inference=min_inf
        )
        self.assertTrue(unload)
        self.assertTrue(reason.startswith("unload ("), reason)

        # Exact boundary: free == required -> False; free == required - 1 -> True
        required = 10 * GIB + min_inf + vram_fit.IMAGE_SAFETY_MARGIN_BYTES
        unload_eq, _ = vram_fit.should_unload_local_llm(
            None, estimate=img_10g, effective_free=required, min_inference=min_inf
        )
        self.assertFalse(unload_eq)
        unload_below, _ = vram_fit.should_unload_local_llm(
            None, estimate=img_10g, effective_free=required - 1, min_inference=min_inf
        )
        self.assertTrue(unload_below)

        # Unknown estimate even with 96 GiB free -> conservative unload
        unload_unk, reason_unk = vram_fit.should_unload_local_llm(
            None, estimate=unknown_est, effective_free=96 * GIB, min_inference=min_inf
        )
        self.assertTrue(unload_unk)
        self.assertTrue(reason_unk.startswith("unload (conservative: "), reason_unk)

        # needs_gpu=False -> skip
        unload_cpu, reason_cpu = vram_fit.should_unload_local_llm(
            None, estimate=cpu_est, effective_free=0, min_inference=min_inf
        )
        self.assertFalse(unload_cpu)
        self.assertEqual(reason_cpu, "skip (no GPU nodes)")

        # CPU/MPS mode: effective_free_vram()=None & cpu_mode()=True -> skip (CPU/MPS mode)
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=None),
            mock.patch.object(model_management, "cpu_mode", return_value=True),
            mock.patch.object(model_management, "mps_mode", return_value=False),
        ):
            unload_mode, reason_mode = vram_fit.should_unload_local_llm(
                None, estimate=img_10g, min_inference=min_inf
            )
        self.assertFalse(unload_mode)
        self.assertEqual(reason_mode, "skip (CPU/MPS mode)")

        # CUDA telemetry failure: effective_free_vram()=None & cpu_mode()=False -> unload
        with (
            mock.patch.object(vram_fit, "effective_free_vram", return_value=None),
            mock.patch.object(model_management, "cpu_mode", return_value=False),
            mock.patch.object(model_management, "mps_mode", return_value=False),
        ):
            unload_tel, reason_tel = vram_fit.should_unload_local_llm(
                None, estimate=img_10g, min_inference=min_inf
            )
        self.assertTrue(unload_tel)
        self.assertEqual(reason_tel, "unload (VRAM telemetry unavailable)")


if __name__ == "__main__":
    unittest.main()
