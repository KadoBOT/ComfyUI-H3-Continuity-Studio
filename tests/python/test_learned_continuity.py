"""CPU unit & mathematical invariant tests for Colab-trained MiniMax H3 continuity weights."""

from __future__ import annotations

import gc
import math
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import torch
import torch.nn as nn
from safetensors.torch import save_file

from h3_continuity import learned_continuity as lc


class LearnedContinuityTests(unittest.TestCase):
    def test_bundled_safetensors_exist_compact_and_finite(self) -> None:
        files = (
            lc.WEIGHTS_DIR / lc.VAE_CALIBRATOR_FILENAME,
            lc.WEIGHTS_DIR / lc.SEAM_LORA_FILENAME,
            lc.WEIGHTS_DIR / lc.SEAM_ADAPTER_FILENAME,
        )
        total_bytes = 0
        for fp in files:
            self.assertTrue(fp.is_file(), f"Missing bundled learned weights: {fp}")
            sz = fp.stat().st_size
            self.assertGreater(sz, 1024, f"Weight file unexpectedly tiny: {fp}")
            self.assertLess(sz, 5 * 1024 * 1024, f"Single weight file exceeds 5 MB cap: {fp} ({sz} bytes)")
            total_bytes += sz
        # Combined repo weight footprint stays compact (< 5 MB total)
        self.assertLess(total_bytes, 5 * 1024 * 1024, f"Combined weight files exceed 5 MB: {total_bytes}")

        projector, calibrator = lc.load_vae_roundtrip_calibrator(use_cache=False)
        for name, param in list(projector.named_parameters()) + list(calibrator.named_parameters()):
            self.assertTrue(bool(torch.isfinite(param).all()), f"Non-finite parameter {name}")

        # Verify projector actually carries trained phase-distinct weights (Phase 0 != Phase 1)
        p0_w = projector.rgb_factors[0]
        p1_w = projector.rgb_factors[1]
        self.assertGreater(float((p0_w - p1_w).abs().max().item()), 1e-4)
        self.assertGreater(float(calibrator.out_proj.weight.abs().max().item()), 1e-5)

        adapter = lc.load_seam_transition_adapter(use_cache=False)
        for name, param in adapter.named_parameters():
            self.assertTrue(bool(torch.isfinite(param).all()), f"Non-finite seam adapter parameter {name}")
        self.assertGreater(float(adapter.out_proj.weight.abs().max().item()), 1e-5)

        lora_sd = lc.load_seam_continuity_lora_tensors(use_cache=False)
        self.assertEqual(len(lora_sd), len(lc.SEAM_LORA_BLOCKS) * 2 * 3)
        non_zero_ups = 0
        for b_idx in lc.SEAM_LORA_BLOCKS:
            for proj in ("qkv_proj", "out_proj"):
                prefix = f"diffusion_model.blocks.{b_idx}.attn.{proj}"
                down = lora_sd[f"{prefix}.lora_down.weight"]
                up = lora_sd[f"{prefix}.lora_up.weight"]
                alpha = lora_sd[f"{prefix}.alpha"]
                self.assertEqual(down.shape[0], lc.SEAM_LORA_RANK)
                self.assertEqual(up.shape[1], lc.SEAM_LORA_RANK)
                self.assertTrue(bool(torch.isfinite(down).all() and torch.isfinite(up).all()))
                self.assertAlmostEqual(float(alpha.item()), float(lc.SEAM_LORA_RANK), places=4)
                if float(up.float().abs().max().item()) > 1e-6:
                    non_zero_ups += 1
        self.assertEqual(non_zero_ups, len(lc.SEAM_LORA_BLOCKS) * 2)

    def test_phase_photometric_projector_21d_nullspace_orthogonality_and_prefix_preservation(self) -> None:
        projector, _ = lc.load_vae_roundtrip_calibrator()
        torch.manual_seed(7)
        anchor = torch.randn(1, 24, 12, 8, 10, dtype=torch.float32) * 0.6
        drifted = anchor.clone()
        # Shift generated tokens t >= 5 in the RGB subspace
        for t in range(5, 12):
            p = t % 5
            pinv = projector.rgb_pinv[p]
            dz = (torch.tensor([-0.08, -0.06, -0.05]) @ pinv).view(1, 24, 1, 1, 1)
            drifted[:, :, t : t + 1] = drifted[:, :, t : t + 1] + dz

        anchored = projector.apply_photometric_anchor(
            drifted,
            anchor,
            abs_offset=0,
            anchor_offset=0,
            strength=0.85,
            preserve_prefix_tokens=5,
            preserve_suffix_tokens=2,
        )
        # Prefix [:5] and suffix [-2:] strictly untouched (carryErr == 0.0)
        self.assertTrue(torch.equal(anchored[:, :, :5], drifted[:, :, :5]))
        self.assertTrue(torch.equal(anchored[:, :, -2:], drifted[:, :, -2:]))

        # Verify 21-D orthogonal nullspace invariance for every interior token
        for t in range(5, 10):
            p = t % 5
            w_p = projector.rgb_factors[p].float()  # [24, 3]
            q_basis, _ = torch.linalg.qr(w_p, mode="complete")
            null_basis = q_basis[:, 3:]  # [24, 21] orthonormal basis of ker(W_p^T)
            delta_t = (anchored[:, :, t] - drifted[:, :, t]).permute(0, 2, 3, 1).reshape(-1, 24)
            null_leak = (delta_t @ null_basis).abs().max().item()
            self.assertLess(null_leak, 1e-5, f"21-D nullspace leaked at token {t} (phase {p}): {null_leak}")

        # Verify RGB distance to anchor decreased on interior tokens
        rgb_anc = projector.project_rgb(anchor[:, :, 5:10], abs_offset=5, linear_only=True)
        rgb_bef = projector.project_rgb(drifted[:, :, 5:10], abs_offset=5, linear_only=True)
        rgb_aft = projector.project_rgb(anchored[:, :, 5:10], abs_offset=5, linear_only=True)
        err_before = float((rgb_bef.mean(dim=(2, 3, 4)) - rgb_anc.mean(dim=(2, 3, 4))).norm().item())
        err_after = float((rgb_aft.mean(dim=(2, 3, 4)) - rgb_anc.mean(dim=(2, 3, 4))).norm().item())
        self.assertLess(err_after, err_before)

    def test_roundtrip_calibrator_dtypes_prefix_invariance_and_vae_wrapper(self) -> None:
        _, calibrator = lc.load_vae_roundtrip_calibrator()
        torch.manual_seed(19)
        for dt in (torch.float32, torch.float16, torch.bfloat16):
            z = torch.randn(1, 24, 12, 8, 12, dtype=dt)
            out_zero = calibrator(z, strength=0.0)
            self.assertTrue(torch.equal(out_zero, z))

            out = calibrator(z, abs_offset=2, strength=1.0, preserve_prefix_tokens=5, preserve_suffix_tokens=2)
            self.assertEqual(out.dtype, dt)
            self.assertEqual(out.shape, z.shape)
            self.assertTrue(bool(torch.isfinite(out).all()))
            self.assertTrue(torch.equal(out[:, :, :5], z[:, :, :5]))
            self.assertTrue(torch.equal(out[:, :, -2:], z[:, :, -2:]))
            self.assertGreater(float((out[:, :, 5:10].float() - z[:, :, 5:10].float()).abs().max().item()), 1e-4)

        class _MockVAE:
            sample_attr = "minimax_h3_mock"

            def encode(self, pixels: torch.Tensor) -> torch.Tensor:
                t_tok = max(2, pixels.shape[0] // 4)
                return torch.ones(1, 24, t_tok, 6, 8, dtype=torch.float32) * 0.25

            def decode(self, z: torch.Tensor) -> torch.Tensor:
                return z.mean(dim=1, keepdim=True).repeat(1, 3, 1, 1, 1)

        wrapped = lc.wrap_vae_with_calibrator(_MockVAE(), strength=1.0)
        self.assertEqual(wrapped.sample_attr, "minimax_h3_mock")
        raw_z = _MockVAE().encode(torch.zeros(12, 96, 128, 3))
        cal_z = wrapped.encode(torch.zeros(12, 96, 128, 3))
        self.assertEqual(cal_z.shape, raw_z.shape)
        self.assertFalse(torch.allclose(cal_z, raw_z))

    def test_seam_transition_adapter_carry_zero_and_save_load_roundtrip(self) -> None:
        adapter = lc.load_seam_transition_adapter()
        torch.manual_seed(123)
        for dt in (torch.float32, torch.float16, torch.bfloat16):
            z = torch.randn(1, 24, 17, 8, 10, dtype=dt)
            # Inject an artificial seam jump at ctx_tok = 7
            z[:, :, 7:] = z[:, :, 7:] + dt.is_floating_point * torch.tensor(0.5, dtype=dt)
            smoothed = lc.smooth_continuation_seam(z, ctx_tok=7, ending_tokens=2, strength=1.0)
            self.assertEqual(smoothed.dtype, dt)
            self.assertEqual(smoothed.shape, z.shape)
            # Strict carryErr == 0.0 on [:7] and frozen ending [-2:] AND untouched beyond window [7+6 : -2]
            self.assertTrue(torch.equal(smoothed[:, :, :7], z[:, :, :7]))
            self.assertTrue(torch.equal(smoothed[:, :, -2:], z[:, :, -2:]))
            self.assertTrue(torch.equal(smoothed[:, :, 13:15], z[:, :, 13:15]))
            self.assertGreater(float((smoothed[:, :, 7:13].float() - z[:, :, 7:13].float()).abs().max().item()), 1e-4)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "adapter_rt.safetensors"
            lc.save_seam_transition_adapter(adapter, p, metadata={"unit_test": "true"})
            reloaded = lc.load_seam_transition_adapter(p, use_cache=False)
            z_test = torch.randn(1, 24, 12, 6, 6)
            self.assertTrue(torch.allclose(adapter(z_test, 5), reloaded(z_test, 5), atol=1e-6))

    def test_cached_cpu_singletons_remain_immutable_across_cross_device_and_threads(self) -> None:
        projector, calibrator = lc.load_vae_roundtrip_calibrator()
        adapter = lc.load_seam_transition_adapter()

        torch.manual_seed(314)
        z_cpu = torch.randn(1, 24, 12, 8, 10, device="cpu")
        anc_cpu = torch.randn(1, 24, 12, 8, 10, device="cpu")
        z_meta = torch.empty(1, 24, 12, 8, 10, device="meta")

        ref_anchor_cpu = projector.apply_photometric_anchor(z_cpu, anc_cpu, preserve_prefix_tokens=4)
        ref_cal_cpu = calibrator(z_cpu, preserve_prefix_tokens=3)
        ref_seam_cpu = lc.smooth_continuation_seam(z_cpu, ctx_tok=5)

        class _MetaVAE:
            def encode(self, _px: torch.Tensor) -> torch.Tensor:
                return torch.empty(1, 24, 10, 6, 8, device="meta")

        wrapped_meta = lc.wrap_vae_with_calibrator(_MetaVAE(), strength=1.0)

        # Execute every module & wrapper against non-CPU ("meta") tensors, including cross-device (meta z + cpu anchor_z)
        self.assertEqual(projector.project_rgb(z_meta).device.type, "meta")
        self.assertEqual(projector.project_srgb01(z_meta).device.type, "meta")
        self.assertEqual(projector.project_cielab(z_meta).device.type, "meta")
        self.assertEqual(projector.apply_photometric_anchor(z_meta, anc_cpu, preserve_prefix_tokens=4).device.type, "meta")
        self.assertEqual(calibrator(z_meta, preserve_prefix_tokens=3).device.type, "meta")
        self.assertEqual(wrapped_meta.encode(torch.zeros(1)).device.type, "meta")
        self.assertEqual(adapter(z_meta, ctx_tok=5).device.type, "meta")
        self.assertEqual(lc.smooth_continuation_seam(z_meta, ctx_tok=5).device.type, "meta")

        # Cached singletons MUST still reside 100% on CPU without in-place .to() mutation
        for mod_name, mod in (("projector", projector), ("calibrator", calibrator), ("adapter", adapter)):
            for t_name, tensor in list(mod.named_parameters()) + list(mod.named_buffers()):
                self.assertEqual(
                    tensor.device,
                    torch.device("cpu"),
                    f"Cached {mod_name}.{t_name} mutated off CPU onto {tensor.device}",
                )

        # Interleave concurrent meta and CPU calls across 8 threads
        errors: list[BaseException] = []

        def _worker(tid: int) -> None:
            try:
                for step in range(4):
                    if (tid + step) % 2 == 0:
                        _ = wrapped_meta.encode(torch.zeros(1))
                        _ = lc.smooth_continuation_seam(z_meta, ctx_tok=5)
                        _ = projector.apply_photometric_anchor(z_meta, anc_cpu, preserve_prefix_tokens=4)
                    else:
                        a_out = projector.apply_photometric_anchor(z_cpu, anc_cpu, preserve_prefix_tokens=4)
                        c_out = calibrator(z_cpu, preserve_prefix_tokens=3)
                        s_out = lc.smooth_continuation_seam(z_cpu, ctx_tok=5)
                        assert torch.equal(a_out, ref_anchor_cpu)
                        assert torch.equal(c_out, ref_cal_cpu)
                        assert torch.equal(s_out, ref_seam_cpu)
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(errors, [])

    def test_extract_leading_frozen_tokens_3d_4d_5d_and_unmasked_cases(self) -> None:
        self.assertEqual(lc._extract_leading_frozen_tokens(None, 8), 0)
        self.assertEqual(lc._extract_leading_frozen_tokens(torch.ones(1, 1, 8, 8, 8), 8), 0)
        self.assertEqual(lc._extract_leading_frozen_tokens(torch.zeros(1, 1, 8, 8, 8), 8), 0)

        m5 = torch.ones(1, 1, 8, 8, 8)
        m5[:, :, :3] = 0.0
        self.assertEqual(lc._extract_leading_frozen_tokens(m5, 8), 3)

        # 4D mask where spatial H == temporal T (previously mis-indexed spatial rows!)
        m4_same = torch.ones(1, 8, 8, 8)
        m4_same[:, :3] = 0.0
        self.assertEqual(lc._extract_leading_frozen_tokens(m4_same, 8), 3)

        # 4D mask where spatial H != temporal T
        m4_diff = torch.ones(1, 8, 4, 6)
        m4_diff[:, :5] = 0.0
        self.assertEqual(lc._extract_leading_frozen_tokens(m4_diff, 8), 5)

        # 3D mask [T, H, W] and FLF2VA prefix+suffix frozen mask
        m3 = torch.ones(8, 4, 6)
        m3[:2] = 0.0
        m3[6:] = 0.0
        self.assertEqual(lc._extract_leading_frozen_tokens(m3, 8), 2)

    def test_seam_continuity_lora_applies_to_real_minimax_h3_model_on_cpu(self) -> None:
        lora_sd = lc.load_seam_continuity_lora_tensors()
        self.assertIn("diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight", lora_sd)
        self.assertEqual(tuple(lora_sd["diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight"].shape), (4, 5376))
        self.assertEqual(tuple(lora_sd["diffusion_model.blocks.20.attn.qkv_proj.lora_up.weight"].shape), (21504, 4))
        self.assertEqual(tuple(lora_sd["diffusion_model.blocks.20.attn.out_proj.lora_down.weight"].shape), (4, 7168))
        self.assertEqual(tuple(lora_sd["diffusion_model.blocks.20.attn.out_proj.lora_up.weight"].shape), (5376, 4))

        if not os.environ.get("COMFY_ROOT"):
            self.skipTest("COMFY_ROOT not set")

        # Run real ComfyUI MiniMaxH3Model + comfy.sd.load_lora_for_models + WrappersMP.DIFFUSION_MODEL
        # verification in an isolated child Python process so main unittest discovery order stays untouched.
        repo_root = str(Path(__file__).resolve().parents[2])
        script = textwrap.dedent(
            f"""
            import sys, tempfile, torch
            from pathlib import Path
            from safetensors.torch import save_file
            sys.path.insert(0, {repo_root!r})
            from tests.continuity_support import enable_comfy_cpu
            enable_comfy_cpu()

            from comfy.ldm.minimax.model import MiniMaxH3Model
            import comfy.model_patcher
            import comfy.ops
            from h3_continuity import learned_continuity as lc

            torch.manual_seed(99)
            dm = MiniMaxH3Model(
                hidden_size=64,
                num_layers=48,
                token_refiner_num_layers=1,
                num_attention_heads=4,
                attention_head_dim=16,
                ffn_hidden_size=128,
                text_dim=64,
                time_embed_hidden_size=64,
                time_embed_dim=32,
                rope_inv_freq_len=2,
                dtype=torch.float32,
                device=torch.device("cpu"),
                operations=comfy.ops.manual_cast,
            )
            for name, param in dm.named_parameters():
                if "norm" in name:
                    torch.nn.init.ones_(param)
                elif "bias" in name:
                    torch.nn.init.zeros_(param)
                else:
                    torch.nn.init.normal_(param, mean=0.0, std=0.02)
            for _, buf in dm.named_buffers():
                if buf.is_floating_point():
                    torch.nn.init.normal_(buf, mean=0.0, std=0.02)
            dm.rope.inv_freq.copy_(torch.linspace(0.1, 1.0, 2))
            dm.requires_grad_(False)
            dm.eval()

            class _TinyModelConfig:
                unet_config = {{}}

            class _TinyBase(torch.nn.Module):
                def __init__(self, diffusion_model):
                    super().__init__()
                    self.diffusion_model = diffusion_model
                    self.model_config = _TinyModelConfig()

            patcher = comfy.model_patcher.ModelPatcher(
                _TinyBase(dm), load_device=torch.device("cpu"), offload_device=torch.device("cpu")
            )

            with tempfile.TemporaryDirectory() as tmp:
                tiny_lora_path = Path(tmp) / "tiny_seam_lora.safetensors"
                tiny_sd = {{}}
                for b_idx in (20, 24, 32, 47):
                    tiny_sd[f"diffusion_model.blocks.{{b_idx}}.attn.qkv_proj.lora_down.weight"] = torch.randn(4, 64) * 0.25
                    tiny_sd[f"diffusion_model.blocks.{{b_idx}}.attn.qkv_proj.lora_up.weight"] = torch.randn(192, 4) * 0.25
                    tiny_sd[f"diffusion_model.blocks.{{b_idx}}.attn.qkv_proj.alpha"] = torch.tensor(4.0)
                    tiny_sd[f"diffusion_model.blocks.{{b_idx}}.attn.out_proj.lora_down.weight"] = torch.randn(4, 64) * 0.25
                    tiny_sd[f"diffusion_model.blocks.{{b_idx}}.attn.out_proj.lora_up.weight"] = torch.randn(64, 4) * 0.25
                    tiny_sd[f"diffusion_model.blocks.{{b_idx}}.attn.out_proj.alpha"] = torch.tensor(4.0)
                save_file(tiny_sd, str(tiny_lora_path))

                patched_native = lc.apply_seam_continuity_lora(patcher, strength=0.8, path=tiny_lora_path, seam_scoped=False)
                assert patched_native is not patcher
                assert len(patched_native.patches) > 0
                assert len(patcher.patches) == 0

                patched_scoped = lc.apply_seam_continuity_lora(
                    patcher, strength=1.0, path=tiny_lora_path, seam_scoped=True, seam_window_tokens=4
                )
                video_x = torch.randn(1, 24, 7, 4, 4)
                audio_x = torch.randn(1, 32, 2, 12)
                t_step = torch.tensor([500.0])
                ctx = torch.randn(1, 3, 64)
                dmask = torch.ones(1, 1, 7, 4, 4)
                dmask[:, :, :2] = 0.0

                with torch.no_grad():
                    scoped_t_opts = dict(patched_scoped.model_options["transformer_options"])

                    # Clip 1 unmasked (denoise_mask=None or all-1s): seam_scoped=True MUST be an exact no-op!
                    out_clean_nomask = dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options={{}}, denoise_mask=None)
                    out_scoped_nomask = dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options=dict(scoped_t_opts), denoise_mask=None)
                    assert torch.equal(out_scoped_nomask[0], out_clean_nomask[0]), "seam_scoped leaked onto unmasked Clip 1 (None)!"

                    all_ones_mask = torch.ones(1, 1, 7, 4, 4)
                    out_clean_ones = dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options={{}}, denoise_mask=all_ones_mask)
                    out_scoped_ones = dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options=dict(scoped_t_opts), denoise_mask=all_ones_mask)
                    assert torch.equal(out_scoped_ones[0], out_clean_ones[0]), "seam_scoped leaked onto all-1s Clip 1!"

                    # Clip 2+ continuation (c_tok = 2): seam_scoped=True actively modifies post-seam tokens
                    out_clean = dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options={{}}, denoise_mask=dmask)
                    out_scoped = dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options=dict(scoped_t_opts), denoise_mask=dmask)
                    assert float((out_scoped[0][:, :, 2:] - out_clean[0][:, :, 2:]).abs().max().item()) > 1e-4

                    hooked_dm = lc.apply_seam_continuity_lora(
                        dm, strength=1.0, path=tiny_lora_path, seam_scoped=True, seam_window_tokens=4
                    )
                    out_hooked = hooked_dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options={{}}, denoise_mask=dmask)
                    assert torch.allclose(out_scoped[0], out_hooked[0], atol=1e-6)
                    out_hooked_nomask = hooked_dm([video_x.clone(), audio_x.clone()], t_step, ctx, transformer_options={{}}, denoise_mask=None)
                    assert torch.equal(out_hooked_nomask[0], out_clean_nomask[0])
            """
        )
        env = dict(os.environ)
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, f"Subprocess MiniMaxH3Model LoRA test failed:\n{proc.stderr}\n{proc.stdout}")

    def test_comfy_nodes_h3c_learned_continuity_and_seam_latent_polish_execute_cleanly(self) -> None:
        self.assertTrue(hasattr(lc, "H3C_LearnedContinuity"), "H3C_LearnedContinuity node missing")
        self.assertTrue(hasattr(lc, "H3C_SeamLatentPolish"), "H3C_SeamLatentPolish node missing")

        lc_schema = lc.H3C_LearnedContinuity.define_schema()
        self.assertEqual(lc_schema.node_id, "H3C_LearnedContinuity")
        self.assertEqual(lc_schema.display_name, "H3 Learned Continuity (Colab Weights)")
        lc_in_names = [inp.id for inp in lc_schema.inputs]
        self.assertEqual(
            lc_in_names,
            [
                "model",
                "vae",
                "segment",
                "enable_vae_calibrator",
                "calibrator_weights",
                "calibrator_blend",
                "enable_seam_lora",
                "lora_weights",
                "seam_lora_strength",
                "seam_scoped",
            ],
        )

        sp_schema = lc.H3C_SeamLatentPolish.define_schema()
        self.assertEqual(sp_schema.node_id, "H3C_SeamLatentPolish")
        self.assertEqual(sp_schema.display_name, "H3 Seam Latent Polish")
        sp_in_names = [inp.id for inp in sp_schema.inputs]
        self.assertEqual(
            sp_in_names,
            [
                "latent",
                "segment",
                "enable_seam_adapter",
                "adapter_weights",
                "seam_adapter_strength",
                "enable_phase_deflicker",
                "deflicker_strength",
                "enable_audio_stabilizer",
                "audio_stabilizer_strength",
            ],
        )

        # 1. Execute H3C_LearnedContinuity on mock VAE + 48-block attention module
        class _MockVAE:
            def encode(self, px: torch.Tensor) -> torch.Tensor:
                return torch.ones(1, 24, 6, 8, 8, dtype=torch.float32) * 0.2

            def decode(self, z: torch.Tensor) -> torch.Tensor:
                return z

        class _DummyAttn(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.qkv_proj = torch.nn.Linear(5376, 21504, bias=False)
                self.out_proj = torch.nn.Linear(7168, 5376, bias=False)

        class _DummyBlock(torch.nn.Module):
            def __init__(self, active: bool) -> None:
                super().__init__()
                self.attn = _DummyAttn() if active else None

        class _DummyDM(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.blocks = torch.nn.ModuleList(
                    [_DummyBlock(i == 20) for i in range(48)]
                )

            def forward(self, x: torch.Tensor, timestep: torch.Tensor, context: torch.Tensor, **kwargs) -> torch.Tensor:
                return x

        class _SegStub:
            context_frames = 39
            carried_video = torch.randn(1, 24, 12, 8, 8)
            carried_audio = torch.randn(1, 32, 2, 65)
            carried_ticks = 65
            carried_audio_start = 0
            ending_video = None
            ending_audio = None
            frames = 124
            timeline: dict = {}

        dm = _DummyDM()
        out_lc = lc.H3C_LearnedContinuity.execute(
            dm,
            vae=_MockVAE(),
            segment=_SegStub(),
            enable_vae_calibrator=True,
            calibrator_weights=lc.VAE_CALIBRATOR_FILENAME,
            calibrator_blend=1.0,
            enable_seam_lora=True,
            lora_weights=lc.SEAM_LORA_FILENAME,
            seam_lora_strength=0.65,
            seam_scoped=True,
        )
        patched_model, cal_vae, lc_info = out_lc.result
        self.assertIsInstance(cal_vae, lc.CalibratedVAEWrapper)
        self.assertNotEqual(float((cal_vae.encode(torch.zeros(1)) - _MockVAE().encode(torch.zeros(1))).abs().max()), 0.0)
        self.assertIsNot(patched_model, dm)
        self.assertIn("CalibratedVAEWrapper", lc_info)
        self.assertIn("seam_scoped", lc_info)
        self.assertIn("continuation", lc_info)

        # Disabled passthrough check
        out_lc_off = lc.H3C_LearnedContinuity.execute(
            dm,
            vae=_MockVAE(),
            enable_vae_calibrator=False,
            enable_seam_lora=False,
        )
        self.assertNotIsInstance(out_lc_off.result[1], lc.CalibratedVAEWrapper)

        # 2. Execute H3C_SeamLatentPolish on non-nested latent -> safe untouched passthrough
        non_nested = {"samples": torch.randn(1, 4, 32, 32)}
        out_non = lc.H3C_SeamLatentPolish.execute(non_nested)
        self.assertIs(out_non.result[0], non_nested)
        self.assertIn("non-nested", out_non.result[1])

        # 3. Execute H3C_SeamLatentPolish on real H3 nested (video, audio) latent (both segment & noise_mask paths)
        class _NestedPair:
            is_nested = True

            def __init__(self, tensors):
                self.tensors = tuple(tensors)

        torch.manual_seed(2026)
        vid = torch.randn(1, 24, 37, 8, 10, dtype=torch.float32) * 0.4
        # Inject artificial seam jump at ctx_tok=12 (39 frames) + Phase-0 pulse
        vid[:, :, 12:] = vid[:, :, 12:] + 0.45
        for p0 in range(15, 37, 5):
            vid[:, :, p0] = vid[:, :, p0] + 0.20

        aud = torch.randn(1, 32, 2, 207, dtype=torch.float32) * 0.25
        aud[..., 65:] = aud[..., 65:] * 1.45 + 0.35

        seg = _SegStub()
        seg.carried_video = vid[:, :, :12].clone()
        seg.carried_audio = aud[..., :65].clone()

        class _FakeReceipt:
            complete = True

            def __init__(self, initial_digest: bytes) -> None:
                self.accepted = {initial_digest}

        from h3_continuity.disk_cache import content_digest

        nested_in = _NestedPair((vid.clone(), aud.clone()))
        receipt = _FakeReceipt(content_digest(nested_in))
        h3_latent = {"samples": nested_in, "_h3c_protection_receipt": receipt}

        out_sp = lc.H3C_SeamLatentPolish.execute(
            h3_latent,
            segment=seg,
            enable_seam_adapter=True,
            adapter_weights=lc.SEAM_ADAPTER_FILENAME,
            seam_adapter_strength=0.60,
            enable_phase_deflicker=True,
            deflicker_strength=0.35,
            enable_audio_stabilizer=True,
            audio_stabilizer_strength=0.50,
        )
        polished_lat, sp_info = out_sp.result
        p_vid, p_aud = polished_lat["samples"].tensors

        # Strict carryErr == 0.0 on frozen [:12] video tokens and frozen [:65] audio ticks!
        self.assertTrue(torch.equal(p_vid[:, :, :12], vid[:, :, :12]))
        self.assertTrue(torch.equal(p_aud[..., :65], aud[..., :65]))
        # Generated tokens and generated audio ticks were actively polished
        self.assertGreater(float((p_vid[:, :, 12:] - vid[:, :, 12:]).abs().max().item()), 1e-4)
        self.assertGreater(float((p_aud[..., 65:] - aud[..., 65:]).abs().max().item()), 1e-4)
        # ProtectionReceipt chain updated cleanly
        self.assertIn(content_digest(polished_lat["samples"]), receipt.accepted)
        self.assertIn("seam_adapter", sp_info)
        self.assertIn("phase_deflicker", sp_info)
        self.assertIn("audio_stabilizer", sp_info)

        # Noise-mask-only fallback (segment=None) with prefix + suffix pins
        vm = torch.ones(1, 1, 37, 8, 10)
        vm[:, :, :5] = 0.0
        vm[:, :, -2:] = 0.0
        am = torch.ones(1, 32, 2, 207)
        am[..., :9] = 0.0
        am[..., -9:] = 0.0
        masked_lat = {
            "samples": _NestedPair((vid.clone(), aud.clone())),
            "noise_mask": _NestedPair((vm, am)),
        }
        out_mask = lc.H3C_SeamLatentPolish.execute(masked_lat, segment=None)
        m_vid, m_aud = out_mask.result[0]["samples"].tensors
        self.assertTrue(torch.equal(m_vid[:, :, :5], vid[:, :, :5]))
        self.assertTrue(torch.equal(m_vid[:, :, -2:], vid[:, :, -2:]))
        self.assertTrue(torch.equal(m_aud[..., :9], aud[..., :9]))
        self.assertTrue(torch.equal(m_aud[..., -9:], aud[..., -9:]))

    def test_disk_cache_lazy_status_resolves_segment_through_unevaluated_continuity_protection(self) -> None:
        """At H3C_DiskCache.check_lazy_status time on Clip 1, H3C_Timeline is evaluated for cache keys
        while H3C_ContinuityProtection (behind the lazy result branch) has NOT executed yet.
        describe_key must resolve H3C_SeamLatentPolish.segment upstream through H3C_ContinuityProtection
        and match the post-execution cache key identically."""
        from types import SimpleNamespace
        from h3_continuity import disk_cache, nodes

        class _DynPrompt:
            def __init__(self, graph: dict[str, dict]) -> None:
                self._graph = graph

            def has_node(self, nid: str) -> bool:
                return str(nid) in self._graph

            def get_node(self, nid: str) -> dict:
                return self._graph[str(nid)]

        class _OutputCache:
            def __init__(self, entries: dict[str, tuple]) -> None:
                self._entries = entries

            def get_local(self, nid: str):
                val = self._entries.get(str(nid))
                return SimpleNamespace(outputs=val) if val is not None else None

        graph = {
            "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
            "1672": {"class_type": "H3C_Timeline", "inputs": {"name": "seq_rc1"}},
            "10301": {
                "class_type": "H3C_LearnedContinuity",
                "inputs": {
                    "model": ["10", 0],
                    "enable_vae_calibrator": True,
                    "calibrator_weights": lc.VAE_CALIBRATOR_FILENAME,
                    "calibrator_blend": 1.0,
                    "enable_seam_lora": True,
                    "lora_weights": lc.SEAM_LORA_FILENAME,
                    "seam_lora_strength": 0.65,
                    "seam_scoped": True,
                },
            },
            "10302": {
                "class_type": "H3C_ContinuationModel",
                "inputs": {"model": ["10301", 0], "segment": ["1672", 3], "stg_scale": 0.65, "stg_mode": "hybrid"},
            },
            "10303": {
                "class_type": "H3C_SceneMemoryLoRA",
                "inputs": {"model": ["10302", 0], "segment": ["1672", 3], "enabled": True, "strength": 0.85},
            },
            "9858": {
                "class_type": "H3C_ContinuityProtection",
                "inputs": {
                    "model": ["10303", 0],
                    "latent": ["1672", 1],
                    "segment": ["1672", 3],
                    "enabled": True,
                    "mode": "wavelet_ot",
                    "strength": 0.70,
                },
            },
            "116": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {"model": ["9858", 0], "positive": ["1672", 0], "latent_image": ["9858", 1], "seed": ["1672", 2]},
            },
            "10304": {
                "class_type": "H3C_SeamLatentPolish",
                "inputs": {
                    "latent": ["116", 0],
                    "segment": ["9858", 2],
                    "enable_seam_adapter": True,
                    "adapter_weights": lc.SEAM_ADAPTER_FILENAME,
                    "seam_adapter_strength": 0.60,
                    "enable_phase_deflicker": True,
                    "deflicker_strength": 0.35,
                    "enable_audio_stabilizer": True,
                    "audio_stabilizer_strength": 0.50,
                },
            },
            "9660": {
                "class_type": "H3C_DiskCache",
                "inputs": {
                    "result": ["10304", 0],
                    "keys.key0": ["1672", 0],
                    "keys.key1": ["1672", 1],
                    "keys.key2": ["1672", 2],
                    "mode": "use",
                    "namespace": "first_pass",
                },
            },
        }

        with tempfile.TemporaryDirectory() as tmp:
            import copy
            from dataclasses import replace
            from h3_continuity import protection, store, timing

            seq_ref = nodes.SequenceRef("seq_rc1", tmp, 1, None, None, None)
            fresh_seg = nodes.SegmentPlan(seq_ref, 0, 0, 56, (8, 10), None, None)
            pos_val = "pos_cond_stub"
            lat_val = {"samples": torch.zeros(1, 24, 15, 8, 10)}
            seed_val = 1234567
            key_values = {"key0": pos_val, "key1": lat_val, "key2": seed_val}

            # 1. check_lazy_status phase on Clip 1: ONLY H3C_Timeline ("1672") is in output_cache; "9858" has NOT run!
            lazy_exec_list = SimpleNamespace(
                output_cache=_OutputCache({"1672": (pos_val, lat_val, seed_val, fresh_seg)})
            )
            key_lazy, _ = disk_cache.describe_key(_DynPrompt(graph), "9660", "first_pass", key_values, lazy_exec_list)

            # 2. execute() phase after sampling on Clip 1: "9858" has ALSO run -> cache key MUST match key_lazy!
            post_exec_list = SimpleNamespace(
                output_cache=_OutputCache(
                    {
                        "1672": (pos_val, lat_val, seed_val, fresh_seg),
                        "9858": ("model_stub", lat_val, fresh_seg, "passthrough"),
                    }
                )
            )
            key_post, _ = disk_cache.describe_key(_DynPrompt(graph), "9660", "first_pass", key_values, post_exec_list)
            self.assertEqual(key_lazy, key_post)

            # 3. Clip 2 active continuation with a real saved root anchor seg_0001 on disk:
            #    MUST resolve through unevaluated active 9858:2 and match post-execution key identically!
            root_tokens = timing.tokens_for_frames(56)
            root_video = torch.randn(1, 24, root_tokens, 8, 10) * 0.3 + 0.1
            root_audio = torch.randn(1, 32, 2, timing.ticks_for_frames(56)) * 0.2
            root_entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": 56,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 160,
                "latent_height": 128,
                "video": None,
                "audio_sample_rate": None,
                "description": "root",
                "created": "2026-12-29T00:00:01",
                "timeline": {"box": "b1", "layout": "v1"},
            }
            store.save_segment(tmp, root_entry, root_video, root_audio, None)
            store.write_manifest(tmp, {"segments": [root_entry]})

            cont_seg = nodes.SegmentPlan(
                seq_ref,
                39,
                65,
                124,
                (8, 10),
                torch.zeros(1, 24, 12, 8, 10),
                torch.zeros(1, 32, 2, 65),
                protection_source={
                    "status": "ready",
                    "mode": "continuation",
                    "same_shot": True,
                    "source": copy.deepcopy(root_entry),
                    "context_noise": False,
                    "capstone_suppressed": "guide",
                },
            )
            owned_cont = replace(
                cont_seg,
                timeline=copy.deepcopy(cont_seg.timeline),
                protection_source=copy.deepcopy(protection.effective_protection_source(cont_seg)),
            )
            cont_lazy_list = SimpleNamespace(
                output_cache=_OutputCache({"1672": (pos_val, lat_val, seed_val, cont_seg)})
            )
            cont_post_list = SimpleNamespace(
                output_cache=_OutputCache(
                    {
                        "1672": (pos_val, lat_val, seed_val, cont_seg),
                        "9858": ("model_stub", lat_val, owned_cont, "prepared"),
                    }
                )
            )
            key_cont_lazy, _ = disk_cache.describe_key(_DynPrompt(graph), "9660", "first_pass", key_values, cont_lazy_list)
            key_cont_post, _ = disk_cache.describe_key(_DynPrompt(graph), "9660", "first_pass", key_values, cont_post_list)
            self.assertEqual(len(key_cont_lazy), 64)
            self.assertEqual(key_cont_lazy, key_cont_post)

            # Changing any active #9858 parameter invalidates Clip 2's cache key.
            for field_name, new_val in (
                ("mode", "full"),
                ("strength", 0.45),
                ("feature_guard", 0.20),
                ("tail_noise_aug", 0.06),
                ("seam_adapter_strength", 0.30),
                ("attention_balance", 2.0),
                ("attention_blocks", "31-33"),
            ):
                g_mod = copy.deepcopy(graph)
                g_mod["9858"]["inputs"][field_name] = new_val
                key_mod, _ = disk_cache.describe_key(_DynPrompt(g_mod), "9660", "first_pass", key_values, cont_lazy_list)
                self.assertNotEqual(key_cont_lazy, key_mod, f"Expected key change for 9858.{field_name}={new_val!r}")

            # Clip 3 active cut_memory anchored to seg_0001 also matches lazy == post identically.
            cut_seg = nodes.SegmentPlan(
                seq_ref,
                0,
                0,
                56,
                (8, 10),
                None,
                None,
                protection_source={
                    "status": "ready",
                    "mode": "cut_memory",
                    "same_shot": False,
                    "source": copy.deepcopy(root_entry),
                    "context_noise": False,
                    "capstone_suppressed": "Cut memory clip: anchor statistical protection active.",
                },
            )
            owned_cut = replace(
                cut_seg,
                timeline=copy.deepcopy(cut_seg.timeline),
                protection_source=copy.deepcopy(protection.effective_protection_source(cut_seg)),
            )
            key_cut_lazy, _ = disk_cache.describe_key(
                _DynPrompt(graph), "9660", "first_pass", key_values,
                SimpleNamespace(output_cache=_OutputCache({"1672": (pos_val, lat_val, seed_val, cut_seg)})),
            )
            key_cut_post, _ = disk_cache.describe_key(
                _DynPrompt(graph), "9660", "first_pass", key_values,
                SimpleNamespace(output_cache=_OutputCache({
                    "1672": (pos_val, lat_val, seed_val, cut_seg),
                    "9858": ("model_stub", lat_val, owned_cut, "prepared"),
                })),
            )
            self.assertEqual(key_cut_lazy, key_cut_post)
            self.assertNotEqual(key_cut_lazy, key_cont_lazy)

            # Dynamic unevaluated link on a #9858 protection input raises Uncacheable.
            g_dyn = copy.deepcopy(graph)
            g_dyn["dyn"] = {"class_type": "FloatInput", "inputs": {"value": 0.7}}
            g_dyn["9858"]["inputs"]["strength"] = ["dyn", 0]
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(_DynPrompt(g_dyn), "9660", "first_pass", key_values, cont_lazy_list)

            # Pre-evaluated link from a key-source ancestor (cfg feeding both 1672 and 9858) resolves cleanly.
            g_anc = copy.deepcopy(graph)
            g_anc["cfg"] = {"class_type": "TestSettings", "inputs": {"strength": 0.70}}
            g_anc["1672"]["inputs"]["width"] = ["cfg", 0]
            g_anc["9858"]["inputs"]["strength"] = ["cfg", 0]
            anc_lazy = SimpleNamespace(
                output_cache=_OutputCache({"cfg": (0.70,), "1672": (pos_val, lat_val, seed_val, cont_seg)})
            )
            anc_post = SimpleNamespace(
                output_cache=_OutputCache({
                    "cfg": (0.70,),
                    "1672": (pos_val, lat_val, seed_val, cont_seg),
                    "9858": ("model_stub", lat_val, owned_cont, "prepared"),
                })
            )
            key_anc_lazy, _ = disk_cache.describe_key(_DynPrompt(g_anc), "9660", "first_pass", key_values, anc_lazy)
            key_anc_post, _ = disk_cache.describe_key(_DynPrompt(g_anc), "9660", "first_pass", key_values, anc_post)
            self.assertEqual(key_anc_lazy, key_anc_post)

            # Re-rendering root anchor seg_0001 on disk invalidates Clip 2's cache key.
            store.save_segment(tmp, root_entry, root_video + 0.5, root_audio, None)
            lat_path = store._latent_path(tmp, root_entry)
            st = os.stat(lat_path)
            os.utime(lat_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            key_after_root_rerender, _ = disk_cache.describe_key(
                _DynPrompt(graph), "9660", "first_pass", key_values, cont_lazy_list
            )
            self.assertNotEqual(key_cont_lazy, key_after_root_rerender)

            # Missing root anchor on disk raises Uncacheable so live #9858 surfaces the error.
            os.remove(lat_path)
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(_DynPrompt(graph), "9660", "first_pass", key_values, cont_lazy_list)

            # 4. Clip 2 when H3C_ContinuityProtection is explicitly disabled (enabled=False): resolves cleanly!
            graph_off = copy.deepcopy(graph)
            graph_off["9858"]["inputs"]["enabled"] = False
            key_off, _ = disk_cache.describe_key(_DynPrompt(graph_off), "9660", "first_pass", key_values, cont_lazy_list)
            self.assertTrue(len(key_off) == 64)
            self.assertNotEqual(key_off, key_cont_lazy)

    def test_seam_scoped_lora_pauses_malloc_graph_fast_paths_fresh_clips_and_supports_chunked_qkv(self) -> None:
        """Regression for aimdo malloc_graph lifetime, fresh-clip hook fast-path, BlockSparseAttention 4096-row
        chunked qkv_proj, and CalibratedVAEWrapper.encode_tiled."""
        from types import SimpleNamespace
        from unittest import mock

        class _ChunkableAttn(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                torch.manual_seed(123)
                self.qkv_proj = torch.nn.Linear(5376, 21504, bias=False)
                self.out_proj = torch.nn.Linear(7168, 5376, bias=False)

        class _Block(torch.nn.Module):
            def __init__(self, active: bool) -> None:
                super().__init__()
                self.attn = _ChunkableAttn() if active else None

        class _SparseOrDenseDM(torch.nn.Module):
            def __init__(self, chunk_size: int | None = None, permute_prefix: bool = False) -> None:
                super().__init__()
                self.blocks = torch.nn.ModuleList([_Block(i == 20) for i in range(48)])
                self.chunk_size = chunk_size
                self.permute_prefix = permute_prefix

            def forward(self, x: torch.Tensor, timestep: torch.Tensor, context: torch.Tensor, transformer_options=None, **kwargs) -> torch.Tensor:
                attn = self.blocks[20].attn
                assert attn is not None
                n = x.shape[0]
                if self.chunk_size is None:
                    qkv = attn.qkv_proj(x)
                else:
                    # Simulate BlockSparseAttention sink_plan: prefix rows < va may reorder, target video [va:vb] keeps exact rows!
                    work = x
                    layout = (transformer_options or {}).get("minimax_h3_layout")
                    va = next((a for a, _, k in getattr(layout, "segments", ()) if k == "video"), 0)
                    if self.permute_prefix and va > 1:
                        perm = torch.cat([torch.flip(torch.arange(va), dims=(0,)), torch.arange(va, n)])
                        inv = torch.argsort(perm)
                        work = x[perm]
                    parts = [attn.qkv_proj(work[i : i + self.chunk_size]) for i in range(0, n, self.chunk_size)]
                    qkv = torch.cat(parts, dim=0)
                    if self.permute_prefix and va > 1:
                        qkv = qkv[inv]
                return x + attn.out_proj(qkv[:, :7168])

        torch.manual_seed(77)
        dm_dense = _SparseOrDenseDM(chunk_size=None)
        dm_chunk = _SparseOrDenseDM(chunk_size=40, permute_prefix=True)
        dm_chunk.load_state_dict(dm_dense.state_dict())

        wrapped_dense = lc.apply_seam_continuity_lora(dm_dense, strength=0.65, seam_scoped=True)
        wrapped_chunk = lc.apply_seam_continuity_lora(dm_chunk, strength=0.65, seam_scoped=True)

        # 1. Fresh clip (denoise_mask=None): must skip registering forward hooks completely!
        x_seq = torch.randn(130, 5376)
        layout = SimpleNamespace(
            seq_len=130,
            signature=(10, 12, 2, 5, 0),
            segments=((0, 10, "text"), (10, 130, "video")),
        )
        with mock.patch.object(
            dm_dense.blocks[20].attn.qkv_proj,
            "register_forward_hook",
            wraps=dm_dense.blocks[20].attn.qkv_proj.register_forward_hook,
        ) as spy_hook:
            _ = wrapped_dense(x_seq, torch.tensor([500.0]), torch.zeros(1), transformer_options={"minimax_h3_layout": layout}, denoise_mask=None)
            self.assertEqual(spy_hook.call_count, 0, "Fresh clip with denoise_mask=None must fast-path with 0 hooks!")

        # 2. Continuing clip (c_tok=4): pauses malloc_graph on cache populate AND chunked qkv_proj matches dense bit-closely!
        dmask = torch.ones(1, 1, 12, 2, 5)
        dmask[:, :, :4] = 0.0
        pause_count = [0]

        class _PauseCtx:
            def __enter__(self):
                pause_count[0] += 1
                return self

            def __exit__(self, *args):
                return False

        import sys
        fake_prefetch = SimpleNamespace(pause_malloc_graph=lambda *a, **k: _PauseCtx())
        with mock.patch.dict(sys.modules, {"comfy.model_prefetch": fake_prefetch}):
            if "comfy" in sys.modules:
                with mock.patch.object(sys.modules["comfy"], "model_prefetch", fake_prefetch, create=True):
                    out_dense = wrapped_dense(
                        x_seq, torch.tensor([500.0]), torch.zeros(1), transformer_options={"minimax_h3_layout": layout}, denoise_mask=dmask
                    )
            else:
                fake_comfy = SimpleNamespace(model_prefetch=fake_prefetch)
                with mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_prefetch": fake_prefetch}):
                    out_dense = wrapped_dense(
                        x_seq, torch.tensor([500.0]), torch.zeros(1), transformer_options={"minimax_h3_layout": layout}, denoise_mask=dmask
                    )
        self.assertGreater(pause_count[0], 0, "Sidecar LoRA cache populate must pause malloc_graph!")

        out_chunk = wrapped_chunk(
            x_seq, torch.tensor([500.0]), torch.zeros(1), transformer_options={"minimax_h3_layout": layout}, denoise_mask=dmask
        )
        base_out = dm_dense(x_seq, torch.tensor([500.0]), torch.zeros(1), transformer_options={"minimax_h3_layout": layout})
        self.assertGreater(float((out_dense - base_out).abs().max().item()), 1e-4)
        self.assertTrue(
            torch.allclose(out_chunk, out_dense, rtol=1e-4, atol=1e-5),
            f"Chunked BlockSparseAttention qkv_proj diverged from dense: max diff={float((out_chunk - out_dense).abs().max().item())}",
        )

        # 3. CalibratedVAEWrapper.encode_tiled applies identical calibration to encode
        class _TiledVAE:
            def encode(self, px: torch.Tensor) -> torch.Tensor:
                return torch.ones(1, 24, 6, 8, 8, dtype=torch.float32) * 0.25

            def encode_tiled(self, px: torch.Tensor, **kwargs) -> torch.Tensor:
                return torch.ones(1, 24, 6, 8, 8, dtype=torch.float32) * 0.25

        c_vae = lc.wrap_vae_with_calibrator(_TiledVAE(), strength=1.0)
        z_enc = c_vae.encode(torch.zeros(1))
        z_tiled = c_vae.encode_tiled(torch.zeros(1), tile_x=256)
        self.assertTrue(torch.equal(z_enc, z_tiled))
        self.assertFalse(torch.equal(z_tiled, _TiledVAE().encode_tiled(torch.zeros(1))))

        # 4. Validate repo-tracked rc1 continuity workflow JSON:
        # [10302] H3C_ContinuationModel must preserve v3.0.3 prefix [seam_lora_strength, seam_lora_scoped]
        # and use stg_mode='context_contrast' so Box 1 / hard cuts pass through at 0 VRAM overhead.
        rc1_wf = Path(__file__).resolve().parents[2] / "examples" / "default_workflow_v3.1.0_rc1_continuity.json"
        self.assertTrue(rc1_wf.is_file(), f"Missing repo-tracked workflow: {rc1_wf}")
        import json
        wf_data = json.loads(rc1_wf.read_text(encoding="utf-8"))
        by_id = {n.get("id"): n for n in wf_data.get("nodes", []) if isinstance(n, dict)}
        self.assertIn(10302, by_id)
        self.assertEqual(by_id[10302].get("widgets_values"), [0.0, False, 0.65, "context_contrast", "28", 0.1, 0.38])
        self.assertEqual((by_id[10302].get("widgets_values_named") or {}).get("stg_mode"), "context_contrast")
        self.assertEqual((by_id[10302].get("widgets_values_named") or {}).get("stg_scale"), 0.65)

    def test_calibrated_vae_skips_single_frame_t1_and_adapter_avoids_cross_phase_ghosting(self) -> None:
        # 1. CalibratedVAEWrapper must leave T == 1 single-frame encodes (continuation guides / stills) bit-exact.
        class _SingleAndMultiVAE:
            def encode(self, px: torch.Tensor) -> torch.Tensor:
                t_tok = int(px.shape[0])
                return torch.ones(1, 24, t_tok, 6, 8, dtype=torch.float32) * 0.25

        raw_vae = _SingleAndMultiVAE()
        cal_vae = lc.wrap_vae_with_calibrator(raw_vae, strength=1.0)
        z1_raw = raw_vae.encode(torch.zeros(1, 16, 16, 3))
        z1_cal = cal_vae.encode(torch.zeros(1, 16, 16, 3))
        self.assertTrue(torch.equal(z1_cal, z1_raw))
        z5_raw = raw_vae.encode(torch.zeros(5, 16, 16, 3))
        z5_cal = cal_vae.encode(torch.zeros(5, 16, 16, 3))
        self.assertFalse(torch.equal(z5_cal, z5_raw))

        # 2. H3SeamTransitionAdapter must NOT bleed a Phase-0 offset at prefix[-2] (c_tok=12 -> idx 10 is Phase 0!)
        #    nor spatially ghost prefix[-1] onto an uncorrelated post-seam composition shift.
        adapter = lc.load_seam_transition_adapter()
        torch.manual_seed(909)
        frame_a = torch.randn(1, 24, 1, 10, 12)
        frame_b = torch.randn(1, 24, 1, 10, 12)  # completely different post-seam composition (cos ~ 0)
        # Normalize both frames to identical per-channel spatial mean & std so stat_res == 0.
        frame_b = (frame_b - frame_b.mean(dim=(-2, -1), keepdim=True)) / frame_b.std(dim=(-2, -1), unbiased=False, keepdim=True).clamp_min(1e-5)
        frame_b = frame_b * frame_a.std(dim=(-2, -1), unbiased=False, keepdim=True) + frame_a.mean(dim=(-2, -1), keepdim=True)
        z_shift = torch.cat([frame_a.repeat(1, 1, 12, 1, 1), frame_b.repeat(1, 1, 10, 1, 1)], dim=2)
        # Put a strong Phase-0 offset at t=10 (prefix[-2]) to verify cross-phase velocity is ignored!
        z_shift[:, :, 10] -= 0.50
        out_shift = adapter(z_shift, ctx_tok=12, strength=1.0)
        # Spatial gate shuts off kin_res + net_res on composition shift -> zero ghosting on post[0]!
        self.assertLess(float((out_shift[:, :, 12] - z_shift[:, :, 12]).abs().max().item()), 1e-5)

    @staticmethod
    def _make_mock_16proj_model_and_lora(
        tmp_dir: Path,
        *,
        hidden_dim: int = 32,
        seed: int = 2026,
    ) -> tuple[nn.Module, Path]:
        """Build a compact 16-projection diffusion model matching ``SEAM_LORA_BLOCKS`` and a matching LoRA file."""

        class _MockAttn(nn.Module):
            def __init__(self, dim: int):
                super().__init__()
                self.qkv_proj = nn.Linear(dim, dim, bias=False)
                self.out_proj = nn.Linear(dim, dim, bias=False)

        class _MockBlock(nn.Module):
            def __init__(self, dim: int):
                super().__init__()
                self.attn = _MockAttn(dim)

        class _MockH3DiffusionModel(nn.Module):
            def __init__(self, num_blocks: int, dim: int):
                super().__init__()
                self.blocks = nn.ModuleList([_MockBlock(dim) for _ in range(num_blocks)])

            def forward(
                self,
                x: torch.Tensor,
                timestep: torch.Tensor,
                context: torch.Tensor,
                transformer_options: dict | None = None,
                **kwargs,
            ) -> torch.Tensor:
                t_tok = int(kwargs.get("t_tok", 10))
                frame_rows = int(kwargs.get("frame_rows", 4))
                va = 2
                vb = va + t_tok * frame_rows
                if transformer_options is not None and "minimax_h3_layout" not in transformer_options:
                    transformer_options["minimax_h3_layout"] = SimpleNamespace(
                        segments=((0, va, "text"), (va, vb, "video")),
                        signature=(1, t_tok, 2, 2),
                        seq_len=int(x.shape[0]),
                    )
                h = x
                for b_idx in lc.SEAM_LORA_BLOCKS:
                    blk = self.blocks[b_idx]
                    h = blk.attn.out_proj(blk.attn.qkv_proj(h))
                return h

        torch.manual_seed(seed)
        dm = _MockH3DiffusionModel(max(lc.SEAM_LORA_BLOCKS) + 1, hidden_dim)
        for p in dm.parameters():
            nn.init.normal_(p, mean=0.0, std=0.05)
        dm.requires_grad_(False)
        dm.eval()

        lora_path = tmp_dir / "mock_16proj_lora.safetensors"
        lora_sd: dict[str, torch.Tensor] = {}
        for b_idx in lc.SEAM_LORA_BLOCKS:
            for proj in ("qkv_proj", "out_proj"):
                prefix = f"diffusion_model.blocks.{b_idx}.attn.{proj}"
                lora_sd[f"{prefix}.lora_down.weight"] = torch.randn(lc.SEAM_LORA_RANK, hidden_dim) * 0.2
                lora_sd[f"{prefix}.lora_up.weight"] = torch.randn(hidden_dim, lc.SEAM_LORA_RANK) * 0.2
                lora_sd[f"{prefix}.alpha"] = torch.tensor(float(lc.SEAM_LORA_RANK))
        save_file(lora_sd, str(lora_path))
        return dm, lora_path

    @staticmethod
    def _run_legacy_sidecar_step(
        dm: nn.Module,
        parsed_pairs: dict[tuple[int, str], tuple[torch.Tensor, torch.Tensor, float]],
        x: torch.Tensor,
        t_step: torch.Tensor,
        ctx: torch.Tensor,
        *,
        denoise_mask: torch.Tensor | None,
        transformer_options: dict | None,
        seam_scoped: bool,
        seam_window_tokens: int,
        counters: dict[str, int] | None = None,
        **kwargs,
    ) -> torch.Tensor:
        """Exact pre-optimization sidecar hook implementation for parity and benchmark comparison."""
        handles = []
        blocks = getattr(dm, "blocks", None)
        if blocks is None:
            return dm(x, t_step, ctx, transformer_options=transformer_options, denoise_mask=denoise_mask, **kwargs)
        dev_cache: dict[tuple[int, str, str], tuple[torch.Tensor, torch.Tensor]] = {}

        def _make_hook(b_idx: int, proj_name: str, down_cpu: torch.Tensor, up_cpu: torch.Tensor, sc: float):
            def _hook(_mod: nn.Module, inputs: tuple[torch.Tensor, ...], output: torch.Tensor) -> torch.Tensor:
                if not inputs or not torch.is_tensor(inputs[0]) or not torch.is_tensor(output):
                    return output
                x_in = inputs[0]

                weights: torch.Tensor | None = None
                if seam_scoped:
                    if seam_window_tokens <= 0 or transformer_options is None:
                        return output
                    layout = transformer_options.get("minimax_h3_layout")
                    v_span = next(((a, z) for a, z, kind in getattr(layout, "segments", ()) if kind == "video"), None)
                    sig = getattr(layout, "signature", None)
                    if v_span is None or not sig or len(sig) < 4 or x_in.shape[0] != getattr(layout, "seq_len", -1):
                        return output
                    va, vb = v_span
                    t_tok = int(sig[1])
                    frame_rows = (vb - va) // max(1, t_tok)
                    if frame_rows <= 0 or va + t_tok * frame_rows != vb:
                        return output
                    c_tok = lc._extract_leading_frozen_tokens(denoise_mask, t_tok)
                    if c_tok <= 0:
                        return output
                    if counters is not None:
                        counters["mask_builds"] += 1
                    weights = torch.zeros(x_in.shape[0], 1, device=x_in.device, dtype=torch.float32)
                    t_weights = torch.zeros(t_tok, device=x_in.device, dtype=torch.float32)
                    lo = max(0, c_tok - 2)
                    hi = min(t_tok, c_tok + int(seam_window_tokens))
                    for ti in range(lo, hi):
                        if ti < c_tok:
                            t_weights[ti] = 0.5 * (ti - lo + 1) / max(1, c_tok - lo)
                        else:
                            u = (ti - c_tok) / float(max(1, seam_window_tokens))
                            t_weights[ti] = 0.5 * (1.0 + math.cos(math.pi * min(1.0, u)))
                    weights[va:vb, 0] = t_weights.repeat_interleave(frame_rows)

                ck = (b_idx, proj_name, str(x_in.device))
                if ck not in dev_cache:
                    if counters is not None:
                        counters["weight_transfers"] += 2
                    dev_cache[ck] = (down_cpu.to(device=x_in.device), up_cpu.to(device=x_in.device))
                d_w, u_w = dev_cache[ck]
                delta = ((x_in.float() @ d_w.T) @ u_w.T) * sc
                if weights is not None:
                    delta = delta * weights
                return output + delta.to(dtype=output.dtype)

            return _hook

        try:
            for (b_idx, proj_name), (d_w, u_w, sc) in parsed_pairs.items():
                if 0 <= b_idx < len(blocks):
                    attn = getattr(blocks[b_idx], "attn", None)
                    proj_mod = getattr(attn, proj_name, None) if attn is not None else None
                    if proj_mod is not None:
                        handles.append(proj_mod.register_forward_hook(_make_hook(b_idx, proj_name, d_w, u_w, sc)))
            return dm(x, t_step, ctx, transformer_options=transformer_options, denoise_mask=denoise_mask, **kwargs)
        finally:
            for h in handles:
                h.remove()

    @staticmethod
    def _parse_lora_pairs(lora_path: Path, strength: float) -> dict[tuple[int, str], tuple[torch.Tensor, torch.Tensor, float]]:
        lora_sd = lc.load_seam_continuity_lora_tensors(path=lora_path, use_cache=False)
        parsed: dict[tuple[int, str], tuple[torch.Tensor, torch.Tensor, float]] = {}
        for key, tensor in lora_sd.items():
            if not key.endswith(".lora_down.weight"):
                continue
            base = key[: -len(".lora_down.weight")]
            up_key = f"{base}.lora_up.weight"
            alpha_key = f"{base}.alpha"
            parts = base.split(".")
            b_idx = int(parts[2])
            proj_name = parts[4]
            down_w = tensor.detach().to(device="cpu", dtype=torch.float32)
            up_w = lora_sd[up_key].detach().to(device="cpu", dtype=torch.float32)
            rank = int(down_w.shape[0])
            alpha_val = float(lora_sd[alpha_key].item()) if alpha_key in lora_sd else float(rank)
            parsed[(b_idx, proj_name)] = (down_w, up_w, float(strength) * (alpha_val / max(1, rank)))
        return parsed

    def test_sidecar_lora_parity_and_noop_exact_equality(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp))
            parsed_pairs = self._parse_lora_pairs(lora_path, strength=1.0)
            self.assertEqual(len(parsed_pairs), 16)

            t_tok, frame_rows = 10, 4
            seq_len = 2 + t_tok * frame_rows
            torch.manual_seed(77)
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([500.0])
            ctx = torch.randn(1, 2, 32)

            with torch.no_grad():
                clean_out = dm(x, t_step, ctx, transformer_options={}, t_tok=t_tok, frame_rows=frame_rows)

                # Parity across multiple c_tok and seam_window_tokens configurations in FP32 (< 1e-6)
                for c_tok in (1, 2, 3, 5):
                    dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
                    dmask[:, :, :c_tok] = 0.0
                    for win in (1, 4, 8):
                        hooked = lc.apply_seam_continuity_lora(
                            dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=win
                        )
                        ref = self._run_legacy_sidecar_step(
                            dm,
                            parsed_pairs,
                            x,
                            t_step,
                            ctx,
                            denoise_mask=dmask,
                            transformer_options={},
                            seam_scoped=True,
                            seam_window_tokens=win,
                            t_tok=t_tok,
                            frame_rows=frame_rows,
                        )
                        got = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
                        max_err = float((got - ref).abs().max().item())
                        self.assertLess(max_err, 1e-6, f"FP32 parity drift for c_tok={c_tok}, win={win}: {max_err}")
                        self.assertGreater(float((got - clean_out).abs().max().item()), 1e-5)

                # Parity when seam_scoped=False
                hooked_unscoped = lc.apply_seam_continuity_lora(dm, strength=1.0, path=lora_path, seam_scoped=False)
                ref_unscoped = self._run_legacy_sidecar_step(
                    dm,
                    parsed_pairs,
                    x,
                    t_step,
                    ctx,
                    denoise_mask=None,
                    transformer_options={},
                    seam_scoped=False,
                    seam_window_tokens=8,
                    t_tok=t_tok,
                    frame_rows=frame_rows,
                )
                got_unscoped = hooked_unscoped(x, t_step, ctx, transformer_options={}, t_tok=t_tok, frame_rows=frame_rows)
                self.assertLess(float((got_unscoped - ref_unscoped).abs().max().item()), 1e-6)

                # Exact equality on c_tok == 0 / no-op steps
                hooked_scoped = lc.apply_seam_continuity_lora(
                    dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=8
                )
                for noop_mask in (None, torch.ones(1, 1, t_tok, 2, 2), torch.zeros(1, 1, t_tok, 2, 2)):
                    out_noop = hooked_scoped(
                        x, t_step, ctx, transformer_options={}, denoise_mask=noop_mask, t_tok=t_tok, frame_rows=frame_rows
                    )
                    self.assertTrue(torch.equal(out_noop, clean_out))

                hooked_zero_win = lc.apply_seam_continuity_lora(
                    dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=0
                )
                dmask_active = torch.ones(1, 1, t_tok, 2, 2)
                dmask_active[:, :, :3] = 0.0
                out_zero_win = hooked_zero_win(
                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask_active, t_tok=t_tok, frame_rows=frame_rows
                )
                self.assertTrue(torch.equal(out_zero_win, clean_out))

    def test_sidecar_lora_caches_weights_hoists_mask_skips_noop_and_evicts_stale_devices(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp))
            t_tok, frame_rows = 10, 4
            seq_len = 2 + t_tok * frame_rows
            torch.manual_seed(101)
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([500.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            dmask[:, :, :3] = 0.0

            hooked = lc.apply_seam_continuity_lora(
                dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=8
            )
            runner = hooked._sidecar
            self.assertEqual(len(runner._targets), 16)
            tracked_ids = {id(t[2]) for t in runner._targets} | {id(t[3]) for t in runner._targets}

            orig_to = torch.Tensor.to
            orig_extract = lc._extract_leading_frozen_tokens
            orig_build_weights = lc._build_seam_weights
            orig_reg_hook = nn.Module.register_forward_hook
            counts = {"transfers": 0, "extract": 0, "mask_builds": 0, "hook_regs": 0}

            def _counting_to(tensor_self: torch.Tensor, *args, **kwargs):
                if id(tensor_self) in tracked_ids:
                    counts["transfers"] += 1
                return orig_to(tensor_self, *args, **kwargs)

            def _counting_extract(mask, t_len):
                counts["extract"] += 1
                return orig_extract(mask, t_len)

            def _counting_build(*args, **kwargs):
                counts["mask_builds"] += 1
                return orig_build_weights(*args, **kwargs)

            def _counting_reg_hook(mod_self, *args, **kwargs):
                counts["hook_regs"] += 1
                return orig_reg_hook(mod_self, *args, **kwargs)

            num_steps = 10
            with (
                torch.no_grad(),
                mock.patch.object(torch.Tensor, "to", _counting_to),
                mock.patch.object(lc, "_extract_leading_frozen_tokens", _counting_extract),
                mock.patch.object(lc, "_build_seam_weights", _counting_build),
                mock.patch.object(nn.Module, "register_forward_hook", _counting_reg_hook),
            ):
                ref_out = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
                for _ in range(num_steps - 1):
                    out = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
                    self.assertTrue(torch.equal(out, ref_out))

                # Weights transfer at most once per projection tensor per device (16 * 2 = 32)
                self.assertEqual(counts["transfers"], 32)
                # Frozen-token extraction and seam mask build run once per forward pass (not 16x per step)
                self.assertEqual(counts["extract"], num_steps)
                self.assertEqual(counts["mask_builds"], num_steps)
                self.assertEqual(set(runner._dev_cache.keys()), {"cpu"})

                # Strict no-op steps skip registering forward hooks completely
                reg_before_noop = counts["hook_regs"]
                for noop_mask in (None, torch.ones(1, 1, t_tok, 2, 2), torch.zeros(1, 1, t_tok, 2, 2)):
                    _ = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=noop_mask, t_tok=t_tok, frame_rows=frame_rows)
                self.assertEqual(counts["hook_regs"], reg_before_noop)

                # Device switch (cpu -> meta) transfers once for meta and evicts stale cpu cache entry
                dm_meta = dm.to("meta")
                hooked_meta = lc.apply_seam_continuity_lora(
                    dm_meta, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=8
                )
                # Reuse the same runner against meta tensors via a meta-compatible forward pass
                runner._dev_cache["stale_device_entry"] = runner._dev_cache["cpu"]
                _ = hooked_meta(
                    torch.empty(seq_len, 32, device="meta"),
                    t_step,
                    ctx,
                    transformer_options={},
                    denoise_mask=dmask,
                    t_tok=t_tok,
                    frame_rows=frame_rows,
                )
                self.assertEqual(set(hooked_meta._sidecar._dev_cache.keys()), {"meta"})

                # Source CPU tensors remain immutable on CPU
                for _, _, down_cpu, up_cpu, _ in hooked_meta._sidecar._targets:
                    self.assertEqual(down_cpu.device, torch.device("cpu"))
                    self.assertEqual(up_cpu.device, torch.device("cpu"))

                # Eviction on same runner when device changes cpu -> meta -> meta
                meta_tracked = {id(t[2]) for t in hooked_meta._sidecar._targets} | {id(t[3]) for t in hooked_meta._sidecar._targets}
                tracked_ids.update(meta_tracked)
                transfers_before_meta_repeat = counts["transfers"]
                _ = hooked_meta(
                    torch.empty(seq_len, 32, device="meta"),
                    t_step,
                    ctx,
                    transformer_options={},
                    denoise_mask=dmask,
                    t_tok=t_tok,
                    frame_rows=frame_rows,
                )
                self.assertEqual(counts["transfers"], transfers_before_meta_repeat)

            # Verify stale device eviction on the original CPU runner when re-run on CPU
            dm_cpu, lora_path_2 = self._make_mock_16proj_model_and_lora(Path(tmp), seed=2027)
            hooked_evict = lc.apply_seam_continuity_lora(
                dm_cpu, strength=1.0, path=lora_path_2, seam_scoped=True, seam_window_tokens=8
            )
            hooked_evict._sidecar._dev_cache["cuda:0"] = {}
            with torch.no_grad():
                _ = hooked_evict(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
            self.assertEqual(set(hooked_evict._sidecar._dev_cache.keys()), {"cpu"})

            # Thread safety across 8 concurrent threads
            errors: list[BaseException] = []
            with torch.no_grad():
                expected_thread_out = hooked_evict(
                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                )

            def _worker() -> None:
                try:
                    with torch.no_grad():
                        for _ in range(4):
                            got = hooked_evict(
                                x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                            )
                            assert torch.allclose(got, expected_thread_out, atol=1e-6)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            threads = [threading.Thread(target=_worker) for _ in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errors, [])

            # GC frees wrapper-scoped device cache when patched model is deleted
            runner_ref = weakref.ref(hooked_evict._sidecar)
            del hooked_evict
            gc.collect()
            self.assertIsNone(runner_ref())

    def test_sidecar_lora_80_step_16_projection_benchmark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp))
            parsed_pairs = self._parse_lora_pairs(lora_path, strength=1.0)
            self.assertEqual(len(parsed_pairs), 16)

            t_tok, frame_rows = 12, 8
            seq_len = 2 + t_tok * frame_rows
            num_steps = 80
            torch.manual_seed(404)
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([500.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 4, dtype=torch.float32)
            dmask[:, :, :3] = 0.0

            before_counts = {"weight_transfers": 0, "mask_builds": 0}
            with torch.no_grad():
                t0 = time.perf_counter()
                before_out = None
                for _ in range(num_steps):
                    before_out = self._run_legacy_sidecar_step(
                        dm,
                        parsed_pairs,
                        x,
                        t_step,
                        ctx,
                        denoise_mask=dmask,
                        transformer_options={},
                        seam_scoped=True,
                        seam_window_tokens=8,
                        counters=before_counts,
                        t_tok=t_tok,
                        frame_rows=frame_rows,
                    )
                before_elapsed = time.perf_counter() - t0

            hooked = lc.apply_seam_continuity_lora(
                dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=8
            )
            tracked_ids = {id(t[2]) for t in hooked._sidecar._targets} | {id(t[3]) for t in hooked._sidecar._targets}
            orig_to = torch.Tensor.to
            orig_build = lc._build_seam_weights
            after_counts = {"weight_transfers": 0, "mask_builds": 0}

            def _counting_to(tensor_self: torch.Tensor, *args, **kwargs):
                if id(tensor_self) in tracked_ids:
                    after_counts["weight_transfers"] += 1
                return orig_to(tensor_self, *args, **kwargs)

            def _counting_build(*args, **kwargs):
                after_counts["mask_builds"] += 1
                return orig_build(*args, **kwargs)

            with (
                torch.no_grad(),
                mock.patch.object(torch.Tensor, "to", _counting_to),
                mock.patch.object(lc, "_build_seam_weights", _counting_build),
            ):
                after_out = None
                for _ in range(num_steps):
                    after_out = hooked(
                        x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                    )

            # Time unpatched execution (without Python Tensor.to monkeypatch overhead)
            with torch.no_grad():
                t1 = time.perf_counter()
                for _ in range(num_steps):
                    hooked(
                        x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                    )
                after_elapsed = time.perf_counter() - t1

            assert before_out is not None and after_out is not None
            max_err = float((after_out - before_out).abs().max().item())
            self.assertLess(max_err, 1e-6, f"Benchmark numerical drift exceeded 1e-6: {max_err}")
            self.assertEqual(before_counts["weight_transfers"], num_steps * 16 * 2)
            self.assertEqual(after_counts["weight_transfers"], 16 * 2)
            self.assertEqual(before_counts["mask_builds"], num_steps * 16)
            self.assertEqual(after_counts["mask_builds"], num_steps)
            self.assertLess(
                after_elapsed,
                before_elapsed * 1.15,
                f"Expected optimized 80-step runtime ({after_elapsed:.4f}s) not to regress vs baseline ({before_elapsed:.4f}s)",
            )

    def test_vae_calibrator_bundle_preserves_custom_ridge_lambda_and_legacy_bundles(self) -> None:
        from safetensors import safe_open

        custom_lambda = 0.25
        projector = lc.PhasePhotometricProjector(hidden_dim=16, ridge_lambda=custom_lambda)
        calibrator = lc.H3LatentRoundtripCalibrator(hidden_channels=16)
        torch.manual_seed(42)
        with torch.no_grad():
            projector.rgb_factors.add_(torch.randn_like(projector.rgb_factors) * 0.05)
        projector.refresh_pinv()

        expected_pinv = lc.compute_ridge_pinv(projector.rgb_factors.detach(), ridge_lambda=custom_lambda)
        default_pinv = lc.compute_ridge_pinv(projector.rgb_factors.detach(), ridge_lambda=lc.PHOTO_RIDGE_LAMBDA)
        self.assertTrue(torch.allclose(projector.rgb_pinv, expected_pinv, atol=1e-6))
        self.assertFalse(torch.allclose(expected_pinv, default_pinv, atol=1e-4))

        with tempfile.TemporaryDirectory() as tmp:
            bundle_path = Path(tmp) / "custom_ridge.safetensors"
            lc.save_vae_calibrator_bundle(projector, calibrator, bundle_path)

            with safe_open(str(bundle_path), framework="pt", device="cpu") as fh:
                meta = fh.metadata() or {}
            self.assertEqual(meta.get("ridge_lambda"), str(custom_lambda))

            reloaded_proj, _ = lc.load_vae_roundtrip_calibrator(bundle_path, use_cache=False)
            self.assertAlmostEqual(reloaded_proj.ridge_lambda, custom_lambda, places=6)
            self.assertTrue(torch.allclose(reloaded_proj.rgb_pinv, expected_pinv, atol=1e-6))

            # Subsequent zero-argument refresh_pinv() must retain the loaded ridge_lambda.
            reloaded_proj.refresh_pinv()
            self.assertTrue(torch.allclose(reloaded_proj.rgb_pinv, expected_pinv, atol=1e-6))

            # Legacy bundle without ridge_lambda metadata must preserve stored rgb_pinv and default ridge_lambda.
            legacy_lambda = 0.4
            legacy_pinv = lc.compute_ridge_pinv(projector.rgb_factors.detach(), ridge_lambda=legacy_lambda)
            legacy_tensors: dict[str, torch.Tensor] = {}
            for k, v in projector.state_dict().items():
                legacy_tensors[f"photometric.{k}"] = (
                    legacy_pinv.detach().float().cpu().contiguous()
                    if k == "rgb_pinv"
                    else v.detach().float().cpu().contiguous()
                )
            for k, v in calibrator.state_dict().items():
                legacy_tensors[f"calibrator.{k}"] = v.detach().float().cpu().contiguous()

            legacy_path = Path(tmp) / "legacy_no_ridge_meta.safetensors"
            save_file(legacy_tensors, str(legacy_path), metadata={})

            legacy_proj, _ = lc.load_vae_roundtrip_calibrator(legacy_path, use_cache=False)
            self.assertAlmostEqual(legacy_proj.ridge_lambda, lc.PHOTO_RIDGE_LAMBDA, places=6)
            self.assertTrue(torch.allclose(legacy_proj.rgb_pinv, legacy_pinv, atol=1e-6))

            # Caller metadata must not contradict the projector's serialized ridge_lambda.
            conflict_path = Path(tmp) / "conflict_meta.safetensors"
            lc.save_vae_calibrator_bundle(
                projector,
                calibrator,
                conflict_path,
                metadata={"ridge_lambda": "999.0", "custom_tag": "keep"},
            )
            with safe_open(str(conflict_path), framework="pt", device="cpu") as fh:
                conflict_meta = fh.metadata() or {}
            self.assertEqual(conflict_meta.get("ridge_lambda"), str(custom_lambda))
            self.assertEqual(conflict_meta.get("custom_tag"), "keep")

            # refresh_pinv(new_lambda) persists across save/load and subsequent zero-arg refresh_pinv().
            updated_lambda = 0.5
            projector.refresh_pinv(updated_lambda)
            updated_pinv = lc.compute_ridge_pinv(projector.rgb_factors.detach(), ridge_lambda=updated_lambda)
            self.assertAlmostEqual(projector.ridge_lambda, updated_lambda, places=6)
            self.assertTrue(torch.allclose(projector.rgb_pinv, updated_pinv, atol=1e-6))
            updated_path = Path(tmp) / "updated_ridge.safetensors"
            lc.save_vae_calibrator_bundle(projector, calibrator, updated_path)
            reloaded_updated, _ = lc.load_vae_roundtrip_calibrator(updated_path, use_cache=False)
            self.assertAlmostEqual(reloaded_updated.ridge_lambda, updated_lambda, places=6)
            self.assertTrue(torch.allclose(reloaded_updated.rgb_pinv, updated_pinv, atol=1e-6))
            reloaded_updated.refresh_pinv()
            self.assertTrue(torch.allclose(reloaded_updated.rgb_pinv, updated_pinv, atol=1e-6))

            # Real bundle with photometric.rgb_pinv stripped: both with custom metadata and without.
            stripped_tensors = {k: v for k, v in legacy_tensors.items() if k != "photometric.rgb_pinv"}
            stripped_custom_path = Path(tmp) / "stripped_custom.safetensors"
            save_file(stripped_tensors, str(stripped_custom_path), metadata={"ridge_lambda": str(custom_lambda)})
            stripped_custom_proj, _ = lc.load_vae_roundtrip_calibrator(stripped_custom_path, use_cache=False)
            self.assertAlmostEqual(stripped_custom_proj.ridge_lambda, custom_lambda, places=6)
            self.assertTrue(torch.allclose(stripped_custom_proj.rgb_pinv, expected_pinv, atol=1e-6))

            stripped_default_path = Path(tmp) / "stripped_default.safetensors"
            save_file(stripped_tensors, str(stripped_default_path), metadata={})
            stripped_default_proj, _ = lc.load_vae_roundtrip_calibrator(stripped_default_path, use_cache=False)
            self.assertAlmostEqual(stripped_default_proj.ridge_lambda, lc.PHOTO_RIDGE_LAMBDA, places=6)
            self.assertTrue(torch.allclose(stripped_default_proj.rgb_pinv, default_pinv, atol=1e-6))

            # strict=True must still reject missing non-rgb_pinv keys.
            broken_tensors = {k: v for k, v in stripped_tensors.items() if k != "photometric.rgb_bias"}
            broken_path = Path(tmp) / "broken_missing_bias.safetensors"
            save_file(broken_tensors, str(broken_path), metadata={})
            with self.assertRaises(RuntimeError):
                lc.load_vae_roundtrip_calibrator(broken_path, use_cache=False)

            # Metadata edge cases: "0" is accepted; invalid values fall back to PHOTO_RIDGE_LAMBDA.
            zero_path = Path(tmp) / "meta_zero.safetensors"
            save_file(stripped_tensors, str(zero_path), metadata={"ridge_lambda": "0"})
            zero_proj, _ = lc.load_vae_roundtrip_calibrator(zero_path, use_cache=False)
            self.assertEqual(zero_proj.ridge_lambda, 0.0)
            self.assertEqual(math.copysign(1.0, zero_proj.ridge_lambda), 1.0)
            zero_pinv = lc.compute_ridge_pinv(projector.rgb_factors.detach(), ridge_lambda=0.0)
            self.assertTrue(torch.allclose(zero_proj.rgb_pinv, zero_pinv, atol=1e-5))

            for bad_meta_val in ("-0.1", "nan", "inf", "bad"):
                bad_path = Path(tmp) / f"meta_{bad_meta_val}.safetensors"
                save_file(legacy_tensors, str(bad_path), metadata={"ridge_lambda": bad_meta_val})
                bad_proj, _ = lc.load_vae_roundtrip_calibrator(bad_path, use_cache=False)
                self.assertAlmostEqual(bad_proj.ridge_lambda, lc.PHOTO_RIDGE_LAMBDA, places=6)
                self.assertTrue(torch.allclose(bad_proj.rgb_pinv, legacy_pinv, atol=1e-6))

    def test_phase_photometric_projector_ridge_lambda_validation(self) -> None:
        # -0.0 normalizes to +0.0 in both __init__ and refresh_pinv.
        proj_neg_zero = lc.PhasePhotometricProjector(hidden_dim=16, ridge_lambda=-0.0)
        self.assertEqual(proj_neg_zero.ridge_lambda, 0.0)
        self.assertEqual(math.copysign(1.0, proj_neg_zero.ridge_lambda), 1.0)

        proj = lc.PhasePhotometricProjector(hidden_dim=16, ridge_lambda=0.1)
        proj.refresh_pinv(-0.0)
        self.assertEqual(proj.ridge_lambda, 0.0)
        self.assertEqual(math.copysign(1.0, proj.ridge_lambda), 1.0)

        # Negative, NaN, inf, and non-numeric values are rejected in __init__ and refresh_pinv.
        for bad_val in (-0.1, float("nan"), float("inf"), float("-inf"), "bad"):
            with self.assertRaises(ValueError):
                lc.PhasePhotometricProjector(hidden_dim=16, ridge_lambda=bad_val)  # type: ignore[arg-type]

        proj.refresh_pinv(0.2)
        for bad_val in (-0.1, float("nan"), float("inf"), float("-inf"), "bad"):
            with self.assertRaises(ValueError):
                proj.refresh_pinv(bad_val)  # type: ignore[arg-type]
            self.assertAlmostEqual(proj.ridge_lambda, 0.2, places=6)

        # If compute_ridge_pinv fails, self.ridge_lambda must not be mutated.
        with mock.patch.object(lc, "compute_ridge_pinv", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                proj.refresh_pinv(0.75)
        self.assertAlmostEqual(proj.ridge_lambda, 0.2, places=6)

    def test_sidecar_lora_prefers_pre_aug_denoise_mask_and_falls_back_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp))
            t_tok, frame_rows = 10, 4
            seq_len = 2 + t_tok * frame_rows
            torch.manual_seed(313)
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([250.0])
            ctx = torch.randn(1, 2, 32)

            pre_aug_mask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            pre_aug_mask[:, :, :3] = 0.0

            # Simulate low-sigma tail_noise_aug raising token 0 above 0.5 while token 1-2 stay < 0.5.
            aug_mask = pre_aug_mask.clone()
            aug_mask[:, :, 0] = 0.72
            aug_mask[:, :, 1] = 0.35

            hooked = lc.apply_seam_continuity_lora(
                dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )

            with torch.no_grad():
                clean_out = dm(x, t_step, ctx, transformer_options={}, t_tok=t_tok, frame_rows=frame_rows)
                expected_out = hooked(
                    x, t_step, ctx, transformer_options={}, denoise_mask=pre_aug_mask, t_tok=t_tok, frame_rows=frame_rows
                )
                self.assertGreater(float((expected_out - clean_out).abs().max().item()), 1e-5)

                # Without h3c_pre_aug_denoise_mask, aug_mask causes c_tok == 0 and exits early.
                without_key_out = hooked(
                    x, t_step, ctx, transformer_options={}, denoise_mask=aug_mask, t_tok=t_tok, frame_rows=frame_rows
                )
                self.assertTrue(torch.equal(without_key_out, clean_out))

                # With h3c_pre_aug_denoise_mask, _SidecarLoRARunner recovers c_tok == 3 and matches expected_out.
                with_key_out = hooked(
                    x,
                    t_step,
                    ctx,
                    transformer_options={lc.PRE_AUG_DENOISE_MASK_KEY: pre_aug_mask},
                    denoise_mask=aug_mask,
                    t_tok=t_tok,
                    frame_rows=frame_rows,
                )
                self.assertTrue(torch.allclose(with_key_out, expected_out, atol=1e-6))

                # Invalid or absent h3c_pre_aug_denoise_mask values fall back cleanly to denoise_mask.
                for bad_val in (None, "not-a-tensor", 42, torch.zeros(t_tok, 2), torch.zeros(1, 1, 0, 2, 2)):
                    fallback_out = hooked(
                        x,
                        t_step,
                        ctx,
                        transformer_options={lc.PRE_AUG_DENOISE_MASK_KEY: bad_val},
                        denoise_mask=pre_aug_mask,
                        t_tok=t_tok,
                        frame_rows=frame_rows,
                    )
                    self.assertTrue(torch.allclose(fallback_out, expected_out, atol=1e-6))

                # Clip 1 (all-ones) and fully frozen (all-zeros) stay strict no-ops with zero hook registrations.
                orig_reg_hook = nn.Module.register_forward_hook
                reg_count = 0

                def _counting_reg_hook(mod_self, *args, **kwargs):
                    nonlocal reg_count
                    reg_count += 1
                    return orig_reg_hook(mod_self, *args, **kwargs)

                with mock.patch.object(nn.Module, "register_forward_hook", _counting_reg_hook):
                    for noop_mask in (torch.ones(1, 1, t_tok, 2, 2), torch.zeros(1, 1, t_tok, 2, 2)):
                        out_direct = hooked(
                            x, t_step, ctx, transformer_options={}, denoise_mask=noop_mask, t_tok=t_tok, frame_rows=frame_rows
                        )
                        out_via_opt = hooked(
                            x,
                            t_step,
                            ctx,
                            transformer_options={lc.PRE_AUG_DENOISE_MASK_KEY: noop_mask},
                            denoise_mask=pre_aug_mask,
                            t_tok=t_tok,
                            frame_rows=frame_rows,
                        )
                        self.assertTrue(torch.equal(out_direct, clean_out))
                        self.assertTrue(torch.equal(out_via_opt, clean_out))
                self.assertEqual(reg_count, 0)

    def test_seam_latent_polish_preserves_spatially_locked_pixels_and_receipt(self) -> None:
        """H3C_SeamLatentPolish must keep vm == 0 spatially locked pixels bit-identical (max_abs_diff == 0.0)."""
        from comfy.nested_tensor import NestedTensor
        from h3_continuity.disk_cache import content_digest

        torch.manual_seed(314)
        video = torch.randn(1, 24, 15, 8, 8, dtype=torch.float32)
        # Inject strong seam jump after ctx_tok=5 so Stages A & B actively modify editable pixels
        video[:, :, 5:] += 0.75
        audio = torch.randn(1, 32, 2, 48, dtype=torch.float32)

        vm = torch.ones(1, 1, 15, 8, 8, dtype=torch.float32)
        vm[:, :, :5] = 0.0          # frozen carried prefix
        vm[:, :, 5:, :4, :] = 0.0   # spatially locked background half (lock_to_boxes=True)
        am = torch.ones(1, 1, 1, 48, dtype=torch.float32)
        am[..., :16] = 0.0

        samples = NestedTensor((video, audio))
        receipt = SimpleNamespace(complete=True, accepted={content_digest(samples)})
        latent = {
            "samples": samples,
            "noise_mask": NestedTensor((vm, am)),
            "_h3c_protection_receipt": receipt,
        }
        seg = SimpleNamespace(
            context_frames=17,
            carried_video=video[:, :, :5].clone(),
            carried_audio=audio[..., :16].clone(),
            carried_ticks=16,
            carried_audio_start=0,
            ending_video=None,
            ending_audio=None,
            timeline={"patch": "p1"},
            sequence=None,
        )

        out_latent, info = lc.H3C_SeamLatentPolish.execute(
            latent=latent,
            segment=seg,
            enable_seam_adapter=True,
            seam_adapter_strength=0.80,
            enable_phase_deflicker=True,
            deflicker_strength=0.60,
            enable_audio_stabilizer=True,
            audio_stabilizer_strength=0.50,
        ).args
        out_vid, out_aud = out_latent["samples"].tensors

        locked_mask = vm.expand_as(video) == 0
        editable_mask = ~locked_mask
        locked_diff = float((out_vid[locked_mask] - video[locked_mask]).abs().max().item())
        editable_diff = float((out_vid[editable_mask] - video[editable_mask]).abs().max().item())
        self.assertEqual(locked_diff, 0.0, f"Spatially locked pixels mutated: max_abs_diff={locked_diff}")
        self.assertGreater(editable_diff, 1e-4, "Editable pixels should still be polished")
        self.assertEqual(float((out_aud[..., :16] - audio[..., :16]).abs().max().item()), 0.0)
        self.assertIn(content_digest(out_latent["samples"]), receipt.accepted)
        self.assertIn("carryErr=0.0", info)

    def test_seam_polish_restores_soft_prefix_before_stages_and_reports_measured_carry_err(self):
        """H3C_SeamLatentPolish restores soft-prefix anchors before Stage A/B, logs preRestoreDrift,
        preserves vm_lock, and reports non-zero carryErr when drifted latent has no segment reference."""
        from types import SimpleNamespace
        from comfy.nested_tensor import NestedTensor
        from h3_continuity import latents, soft_prefix_subspace as sps

        torch.manual_seed(77)
        t_tok, h, w = 14, 8, 10
        ctx_tok = 7
        total_ticks = 48
        carried_v = torch.randn(1, 24, ctx_tok, h, w)
        carried_a = torch.randn(1, 32, 2, 24)
        base_video = torch.randn(1, 24, t_tok, h, w)
        base_video[:, :, :ctx_tok] = carried_v
        base_audio = torch.randn(1, 32, 2, total_ticks)
        base_audio[..., :24] = carried_a

        vm = torch.ones(1, 1, t_tok, h, w)
        vm[:, :, :ctx_tok] = 0.0
        vm[:, :, ctx_tok:, :4, :5] = 0.0  # spatial lock on generated frames
        am = torch.ones(1, 1, 1, total_ticks)
        am[..., :24] = 0.0
        init_latent = {
            "samples": NestedTensor((base_video.clone(), base_audio.clone())),
            "noise_mask": NestedTensor((vm, am)),
        }
        soft_latent, soft_cfg = sps.build_soft_prefix_latent(
            init_latent, carried_v, soft_prefix_sigma=0.05, tail_tokens=3
        )
        self.assertIsNotNone(soft_cfg)

        # Simulate unprotected sampler drift on trailing soft-prefix tokens
        drifted_v = soft_latent["samples"].tensors[0].clone()
        drifted_v[:, :, ctx_tok - 3 : ctx_tok] += 0.05
        drifted_latent = dict(
            soft_latent,
            samples=NestedTensor((drifted_v, base_audio.clone())),
        )
        seg = SimpleNamespace(
            context_frames=22,
            carried_video=carried_v.clone(),
            carried_audio=carried_a.clone(),
            carried_ticks=24,
            carried_audio_start=0,
            ending_video=None,
            ending_audio=None,
            soft_prefix=soft_cfg,
            timeline={},
            sequence=None,
        )

        # 1. With segment: restores exact carried anchors before Stage A/B, reports carryErr=0.0 + preRestoreDrift
        out_lat, info = lc.H3C_SeamLatentPolish.execute(
            latent=drifted_latent,
            segment=seg,
            enable_seam_adapter=True,
            seam_adapter_strength=0.60,
            enable_phase_deflicker=True,
            deflicker_strength=0.40,
            enable_audio_stabilizer=True,
            audio_stabilizer_strength=0.50,
        ).args
        out_v, out_a = out_lat["samples"].tensors
        self.assertEqual(
            latents.carried_difference(out_v, out_a, carried_v, carried_a, audio_start=0),
            0.0,
        )
        self.assertIn("carryErr=0.0", info)
        self.assertIn("preRestoreDrift=0.05", info)
        # Spatial lock on generated frames remains bit-exact
        gen_lock_diff = float((out_v[:, :, ctx_tok:, :4, :5] - drifted_v[:, :, ctx_tok:, :4, :5]).abs().max().item())
        self.assertEqual(gen_lock_diff, 0.0)
        # Frozen audio ticks remain bit-exact
        self.assertEqual(float((out_a[..., :24] - carried_a).abs().max().item()), 0.0)

        # 2. Without segment reference: cannot restore, reports non-zero carryErr in info
        out_noseg, info_noseg = lc.H3C_SeamLatentPolish.execute(
            latent=drifted_latent,
            segment=None,
            enable_seam_adapter=True,
            seam_adapter_strength=0.60,
            enable_phase_deflicker=True,
            deflicker_strength=0.40,
            enable_audio_stabilizer=False,
        ).args
        self.assertNotIn("carryErr=0.0)", info_noseg)
        self.assertIn("carryErr=0.05)", info_noseg)

    def test_list_bundled_safetensors_filters_by_kind_allows_custom_and_handles_missing_manifest(self) -> None:
        import shutil
        from h3_continuity import weights_manifest

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        # Real bundled directory: each kind returns only its matching bundled file
        self.assertEqual(
            lc.list_bundled_safetensors(lc.VAE_CALIBRATOR_FILENAME, kind="vae_calibrator"),
            [lc.VAE_CALIBRATOR_FILENAME],
        )
        self.assertEqual(
            lc.list_bundled_safetensors(lc.SEAM_LORA_FILENAME, kind="dit_lora"),
            [lc.SEAM_LORA_FILENAME],
        )
        self.assertEqual(
            lc.list_bundled_safetensors(lc.SEAM_ADAPTER_FILENAME, kind="seam_adapter"),
            [lc.SEAM_ADAPTER_FILENAME],
        )
        all_opts = lc.list_bundled_safetensors(lc.VAE_CALIBRATOR_FILENAME)
        self.assertIn(lc.VAE_CALIBRATOR_FILENAME, all_opts)
        self.assertIn(lc.SEAM_LORA_FILENAME, all_opts)
        self.assertIn(lc.SEAM_ADAPTER_FILENAME, all_opts)

        with tempfile.TemporaryDirectory() as tmp:
            w_dir = Path(tmp) / "weights"
            w_dir.mkdir(parents=True, exist_ok=True)
            for fname in (lc.VAE_CALIBRATOR_FILENAME, lc.SEAM_LORA_FILENAME, lc.SEAM_ADAPTER_FILENAME):
                (w_dir / fname).write_bytes(b"stub-weight")
            custom_name = "my_custom_unmanifested.safetensors"
            (w_dir / custom_name).write_bytes(b"custom-weight")
            outside_file = Path(tmp) / "outside.safetensors"
            outside_file.write_bytes(b"outside")
            link_path = w_dir / "linked.safetensors"
            try:
                os.symlink(outside_file, link_path)
                has_symlink = True
            except OSError:
                has_symlink = False

            shutil.copy2(lc.WEIGHTS_DIR / lc.MANIFEST_FILENAME, w_dir / lc.MANIFEST_FILENAME)
            with mock.patch.object(lc, "WEIGHTS_DIR", w_dir):
                cal_opts = lc.list_bundled_safetensors(lc.VAE_CALIBRATOR_FILENAME, kind="vae_calibrator")
                self.assertEqual(cal_opts, [lc.VAE_CALIBRATOR_FILENAME, custom_name])
                lora_opts = lc.list_bundled_safetensors(lc.SEAM_LORA_FILENAME, kind="dit_lora")
                self.assertEqual(lora_opts, [lc.SEAM_LORA_FILENAME, custom_name])
                ad_opts = lc.list_bundled_safetensors(lc.SEAM_ADAPTER_FILENAME, kind="seam_adapter")
                self.assertEqual(ad_opts, [lc.SEAM_ADAPTER_FILENAME, custom_name])
                if has_symlink:
                    self.assertNotIn("linked.safetensors", cal_opts)

                # Corrupt manifest falls back gracefully to per-kind defaults without leaking other built-ins
                (w_dir / lc.MANIFEST_FILENAME).write_text("{corrupt-json", encoding="utf-8")
                weights_manifest.clear_caches()
                self.assertEqual(
                    lc.list_bundled_safetensors(lc.VAE_CALIBRATOR_FILENAME, kind="vae_calibrator"),
                    [lc.VAE_CALIBRATOR_FILENAME, custom_name],
                )
                self.assertEqual(
                    lc.list_bundled_safetensors(lc.SEAM_LORA_FILENAME, kind="dit_lora"),
                    [lc.SEAM_LORA_FILENAME, custom_name],
                )
                self.assertEqual(
                    lc.list_bundled_safetensors(lc.SEAM_ADAPTER_FILENAME, kind="seam_adapter"),
                    [lc.SEAM_ADAPTER_FILENAME, custom_name],
                )

                # Missing manifest and empty weights dir falls back to default filename for that kind
                (w_dir / lc.MANIFEST_FILENAME).unlink()
                for p in list(w_dir.glob("*.safetensors")):
                    p.unlink()
                weights_manifest.clear_caches()
                self.assertEqual(
                    lc.list_bundled_safetensors(lc.VAE_CALIBRATOR_FILENAME, kind="vae_calibrator"),
                    [lc.VAE_CALIBRATOR_FILENAME],
                )
                self.assertEqual(
                    lc.list_bundled_safetensors(lc.SEAM_LORA_FILENAME, kind="dit_lora"),
                    [lc.SEAM_LORA_FILENAME],
                )
                self.assertEqual(
                    lc.list_bundled_safetensors(lc.SEAM_ADAPTER_FILENAME, kind="seam_adapter"),
                    [lc.SEAM_ADAPTER_FILENAME],
                )

        if hasattr(lc, "H3C_LearnedContinuity") and hasattr(lc, "H3C_SeamLatentPolish"):
            lc_schema = lc.H3C_LearnedContinuity.define_schema()
            by_id = {inp.id: inp for inp in lc_schema.inputs}
            self.assertEqual(by_id["calibrator_weights"].options, [lc.VAE_CALIBRATOR_FILENAME])
            self.assertEqual(by_id["lora_weights"].options, [lc.SEAM_LORA_FILENAME])
            sp_schema = lc.H3C_SeamLatentPolish.define_schema()
            sp_by_id = {inp.id: inp for inp in sp_schema.inputs}
            self.assertEqual(sp_by_id["adapter_weights"].options, [lc.SEAM_ADAPTER_FILENAME])

            # validate_inputs rejects mismatched manifest kinds and passes valid defaults
            self.assertIs(
                lc.H3C_LearnedContinuity.validate_inputs(
                    calibrator_weights=lc.VAE_CALIBRATOR_FILENAME,
                    lora_weights=lc.SEAM_LORA_FILENAME,
                ),
                True,
            )
            err_cal = lc.H3C_LearnedContinuity.validate_inputs(calibrator_weights=lc.SEAM_LORA_FILENAME)
            self.assertIsInstance(err_cal, str)
            self.assertIn("manifest kind", err_cal)
            err_lora = lc.H3C_LearnedContinuity.validate_inputs(lora_weights=lc.VAE_CALIBRATOR_FILENAME)
            self.assertIsInstance(err_lora, str)
            self.assertIn("manifest kind", err_lora)
            self.assertIs(
                lc.H3C_SeamLatentPolish.validate_inputs(adapter_weights=lc.SEAM_ADAPTER_FILENAME),
                True,
            )
            err_ad = lc.H3C_SeamLatentPolish.validate_inputs(adapter_weights=lc.SEAM_LORA_FILENAME)
            self.assertIsInstance(err_ad, str)
            self.assertIn("manifest kind", err_ad)

    def test_resolve_weight_file_confines_paths_enforces_extension_symlinks_and_kind(self) -> None:
        import types
        from h3_continuity import weights_manifest

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            w_dir = root / "weights"
            models_loras = root / "comfy_models" / "loras"
            outside_dir = root / "outside"
            w_dir.mkdir(parents=True)
            models_loras.mkdir(parents=True)
            outside_dir.mkdir(parents=True)

            (w_dir / lc.VAE_CALIBRATOR_FILENAME).write_bytes(b"cal")
            (w_dir / lc.SEAM_LORA_FILENAME).write_bytes(b"lora")
            (w_dir / lc.SEAM_ADAPTER_FILENAME).write_bytes(b"adapter")
            custom_in_weights = w_dir / "custom_cal.safetensors"
            custom_in_weights.write_bytes(b"custom-cal")
            bad_ext_in_weights = w_dir / "not_weights.txt"
            bad_ext_in_weights.write_text("hello", encoding="utf-8")

            custom_in_loras = models_loras / "custom_lora.safetensors"
            custom_in_loras.write_bytes(b"custom-lora")
            outside_safetensors = outside_dir / "escape.safetensors"
            outside_safetensors.write_bytes(b"escape")
            outside_txt = outside_dir / "secret.txt"
            outside_txt.write_text("secret", encoding="utf-8")

            custom_nodes_dir = root / "comfy_custom_nodes"
            custom_nodes_dir.mkdir(parents=True)
            custom_node_weight = custom_nodes_dir / "sneaky.safetensors"
            custom_node_weight.write_bytes(b"sneaky")

            fake_folder_paths = types.ModuleType("folder_paths")
            fake_folder_paths.get_folder_paths = (  # type: ignore[attr-defined]
                lambda name: [str(models_loras)]
                if name == "loras"
                else ([str(custom_nodes_dir)] if name == "custom_nodes" else [])
            )
            fake_folder_paths.folder_names_and_paths = {  # type: ignore[attr-defined]
                "loras": ([str(models_loras)], {".safetensors"}),
                "custom_nodes": ([str(custom_nodes_dir)], set()),
            }

            with mock.patch.object(lc, "WEIGHTS_DIR", w_dir):
                # 1. Standalone (no folder_paths): only WEIGHTS_DIR is allowed
                with mock.patch.dict(sys.modules, {"folder_paths": None}):
                    self.assertEqual(
                        lc._resolve_weight_file(lc.VAE_CALIBRATOR_FILENAME, lc.VAE_CALIBRATOR_FILENAME, expected_kind="vae_calibrator"),
                        (None, lc.VAE_CALIBRATOR_FILENAME),
                    )
                    resolved_custom, name_custom = lc._resolve_weight_file(
                        "custom_cal.safetensors", lc.VAE_CALIBRATOR_FILENAME, expected_kind="vae_calibrator"
                    )
                    self.assertEqual(resolved_custom, Path(os.path.realpath(custom_in_weights)))
                    self.assertEqual(name_custom, "custom_cal.safetensors")

                    # Non-.safetensors rejected
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file("not_weights.txt", lc.VAE_CALIBRATOR_FILENAME)
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(str(outside_txt), lc.VAE_CALIBRATOR_FILENAME)

                    # Outside path rejected even with .safetensors extension
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(str(outside_safetensors), lc.SEAM_LORA_FILENAME)
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(str(custom_in_loras), lc.SEAM_LORA_FILENAME)

                    # Relative traversal, subdirectories, separators, Windows drive prefixes, and absolute '..' rejected
                    for bad_rel in (
                        "../outside/escape.safetensors",
                        "sub/custom_cal.safetensors",
                        r"sub\custom_cal.safetensors",
                        "C:custom_cal.safetensors",
                        r"C:\weights\custom_cal.safetensors",
                        f"{w_dir}/sub/../custom_cal.safetensors",
                    ):
                        with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad_rel!r}"):
                            lc._resolve_weight_file(bad_rel, lc.VAE_CALIBRATOR_FILENAME)

                    # Mismatched manifest/built-in kind rejected
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(lc.SEAM_LORA_FILENAME, lc.VAE_CALIBRATOR_FILENAME, expected_kind="vae_calibrator")
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(lc.VAE_CALIBRATOR_FILENAME, lc.SEAM_LORA_FILENAME, expected_kind="dit_lora")
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(lc.SEAM_LORA_FILENAME, lc.SEAM_ADAPTER_FILENAME, expected_kind="seam_adapter")

                    # Symlink escapes and intra-root symlinks rejected
                    try:
                        escape_link = w_dir / "escape_link.safetensors"
                        os.symlink(outside_safetensors, escape_link)
                        intra_link = w_dir / "intra_link.safetensors"
                        os.symlink(custom_in_weights, intra_link)
                    except OSError:
                        escape_link = None
                        intra_link = None
                    if escape_link is not None and intra_link is not None:
                        with self.assertRaises(ValueError):
                            lc._resolve_weight_file("escape_link.safetensors", lc.VAE_CALIBRATOR_FILENAME)
                        with self.assertRaises(ValueError):
                            lc._resolve_weight_file(str(escape_link), lc.VAE_CALIBRATOR_FILENAME)
                        with self.assertRaises(ValueError):
                            lc._resolve_weight_file("intra_link.safetensors", lc.VAE_CALIBRATOR_FILENAME)

                # 2. With ComfyUI folder_paths registered: models/loras is allowed, outside_dir still rejected
                with mock.patch.dict(sys.modules, {"folder_paths": fake_folder_paths}):
                    resolved_ext, name_ext = lc._resolve_weight_file(
                        str(custom_in_loras), lc.SEAM_LORA_FILENAME, expected_kind="dit_lora"
                    )
                    self.assertEqual(resolved_ext, Path(os.path.realpath(custom_in_loras)))
                    self.assertEqual(name_ext, "custom_lora.safetensors")

                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(str(outside_safetensors), lc.SEAM_LORA_FILENAME, expected_kind="dit_lora")

                    # Non-weight ComfyUI folders like custom_nodes must NOT be admitted by _allowed_weight_roots
                    allowed_canons = {os.path.normcase(os.path.realpath(r)) for r in lc._allowed_weight_roots()}
                    self.assertIn(os.path.normcase(os.path.realpath(models_loras)), allowed_canons)
                    self.assertNotIn(os.path.normcase(os.path.realpath(custom_nodes_dir)), allowed_canons)
                    with self.assertRaises(ValueError):
                        lc._resolve_weight_file(str(custom_node_weight), lc.SEAM_LORA_FILENAME)

                    # Intermediate symlink directory inside models/loras (both escaping and intra-root) rejected
                    real_sub = models_loras / "real_sub"
                    real_sub.mkdir(parents=True)
                    real_sub_weight = real_sub / "nested_lora.safetensors"
                    real_sub_weight.write_bytes(b"nested-lora")
                    self.assertEqual(
                        lc._resolve_weight_file(str(real_sub_weight), lc.SEAM_LORA_FILENAME, expected_kind="dit_lora"),
                        (Path(os.path.realpath(real_sub_weight)), "nested_lora.safetensors"),
                    )

                    # Mocked _is_link_or_junction rejects intermediate NTFS junction even without OS symlink support
                    real_is_link = weights_manifest._is_link_or_junction
                    with mock.patch.object(
                        weights_manifest,
                        "_is_link_or_junction",
                        side_effect=lambda p: Path(p) == Path(os.path.abspath(real_sub)) or real_is_link(p),
                    ):
                        with self.assertRaises(ValueError):
                            lc._resolve_weight_file(str(real_sub_weight), lc.SEAM_LORA_FILENAME)

                    try:
                        sym_sub = models_loras / "link_sub"
                        os.symlink(outside_dir, sym_sub)
                        intra_sym_sub = models_loras / "intra_link_sub"
                        os.symlink(real_sub, intra_sym_sub)
                        ext_junction_to_root = outside_dir / "link_to_loras"
                        os.symlink(models_loras, ext_junction_to_root)
                    except OSError:
                        sym_sub = None
                        intra_sym_sub = None
                        ext_junction_to_root = None
                    if sym_sub is not None and intra_sym_sub is not None and ext_junction_to_root is not None:
                        with self.assertRaises(ValueError):
                            lc._resolve_weight_file(str(sym_sub / "escape.safetensors"), lc.SEAM_LORA_FILENAME)
                        with self.assertRaises(ValueError):
                            lc._resolve_weight_file(str(intra_sym_sub / "nested_lora.safetensors"), lc.SEAM_LORA_FILENAME)
                        # External symlink/junction pointing into an allowed root must be rejected
                        with self.assertRaises(ValueError):
                            lc._resolve_weight_file(str(ext_junction_to_root / "custom_lora.safetensors"), lc.SEAM_LORA_FILENAME)

    def test_weight_stamp_and_cache_descriptors_use_5_tuple_and_invalidate_on_atomic_replace(self) -> None:
        from h3_continuity import weights_manifest

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            w_dir = Path(tmp) / "weights"
            w_dir.mkdir(parents=True)
            cal_fp = w_dir / lc.VAE_CALIBRATOR_FILENAME
            lora_fp = w_dir / lc.SEAM_LORA_FILENAME
            ad_fp = w_dir / lc.SEAM_ADAPTER_FILENAME
            cal_fp.write_bytes(b"cal-payload-v1!!")
            lora_fp.write_bytes(b"lora-payload-v1!")
            ad_fp.write_bytes(b"adap-payload-v1!")

            with mock.patch.object(lc, "WEIGHTS_DIR", w_dir):
                stamp_before = lc._weight_stamp(lc.VAE_CALIBRATOR_FILENAME, lc.VAE_CALIBRATOR_FILENAME, expected_kind="vae_calibrator")
                self.assertEqual(len(stamp_before), 5)
                self.assertEqual(stamp_before, weights_manifest.file_stat_key(cal_fp))

                lc_desc_before = lc.learned_continuity_cache_descriptor(
                    calibrator_weights=lc.VAE_CALIBRATOR_FILENAME,
                    lora_weights=lc.SEAM_LORA_FILENAME,
                )
                sp_desc_before = lc.seam_polish_cache_descriptor(
                    None,
                    adapter_weights=lc.SEAM_ADAPTER_FILENAME,
                )
                self.assertEqual(len(lc_desc_before["cal_stamp"]), 5)
                self.assertEqual(len(lc_desc_before["lora_stamp"]), 5)
                self.assertEqual(len(sp_desc_before["ad_stamp"]), 5)

                # Same-size, same-mtime atomic replacement must invalidate _weight_stamp and descriptors
                for fp in (cal_fp, ad_fp):
                    orig_st = os.stat(fp)
                    tmp_fp = w_dir / f"{fp.name}.tmp"
                    tmp_fp.write_bytes(b"X" * orig_st.st_size)
                    os.utime(tmp_fp, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
                    os.replace(tmp_fp, fp)

                lc_desc_after = lc.learned_continuity_cache_descriptor(
                    calibrator_weights=lc.VAE_CALIBRATOR_FILENAME,
                    lora_weights=lc.SEAM_LORA_FILENAME,
                )
                sp_desc_after = lc.seam_polish_cache_descriptor(
                    None,
                    adapter_weights=lc.SEAM_ADAPTER_FILENAME,
                )
                self.assertNotEqual(lc_desc_before["cal_stamp"], lc_desc_after["cal_stamp"])
                self.assertEqual(lc_desc_before["lora_stamp"], lc_desc_after["lora_stamp"])
                self.assertNotEqual(sp_desc_before["ad_stamp"], sp_desc_after["ad_stamp"])

    @staticmethod
    def _make_mock_attn_mlp_model(num_blocks: int = 26, hidden_dim: int = 16, ffn_dim: int = 24, seed: int = 42) -> nn.Module:
        class _Attn(nn.Module):
            def __init__(self, d: int):
                super().__init__()
                self.qkv_proj = nn.Linear(d, d, bias=False)
                self.out_proj = nn.Linear(d, d, bias=False)

        class _MLP(nn.Module):
            def __init__(self, d: int, ffn: int):
                super().__init__()
                self.fc1 = nn.Linear(d, ffn, bias=False)
                self.fc2 = nn.Linear(ffn, d, bias=False)

        class _Block(nn.Module):
            def __init__(self, d: int, ffn: int):
                super().__init__()
                self.attn = _Attn(d)
                self.mlp = _MLP(d, ffn)

        class _AttnMLPDM(nn.Module):
            def __init__(self):
                super().__init__()
                self.blocks = nn.ModuleList([_Block(hidden_dim, ffn_dim) for _ in range(num_blocks)])

            def forward(
                self,
                x: torch.Tensor,
                timestep: torch.Tensor,
                context: torch.Tensor,
                transformer_options: dict | None = None,
                *,
                block_indices: tuple[int, ...] = (20, 24),
                t_tok: int = 12,
                frame_rows: int = 4,
                chunk_size: int | None = None,
                **kwargs,
            ) -> torch.Tensor:
                va = 2
                vb = va + t_tok * frame_rows
                if transformer_options is not None and "minimax_h3_layout" not in transformer_options:
                    transformer_options["minimax_h3_layout"] = SimpleNamespace(
                        segments=((0, va, "text"), (va, vb, "video")),
                        signature=(1, t_tok, 2, 2),
                        seq_len=int(x.shape[0]),
                    )
                h = x
                for b_idx in block_indices:
                    blk = self.blocks[b_idx]
                    if chunk_size is None:
                        qkv = blk.attn.qkv_proj(h)
                    else:
                        qkv = torch.cat([blk.attn.qkv_proj(h[i : i + chunk_size]) for i in range(0, h.shape[0], chunk_size)], dim=0)
                    h = h + blk.attn.out_proj(qkv)
                    if chunk_size is None:
                        m1 = torch.nn.functional.silu(blk.mlp.fc1(h))
                    else:
                        m1 = torch.cat(
                            [torch.nn.functional.silu(blk.mlp.fc1(h[i : i + chunk_size])) for i in range(0, h.shape[0], chunk_size)],
                            dim=0,
                        )
                    h = h + blk.mlp.fc2(m1)
                return h

        torch.manual_seed(seed)
        dm = _AttnMLPDM()
        for p in dm.parameters():
            nn.init.normal_(p, mean=0.0, std=0.05)
        dm.requires_grad_(False)
        dm.eval()
        return dm

    def test_sidecar_lora_applies_attn_mlp_exported_by_scene_lora_strictly_inside_seam(self) -> None:
        from collections import OrderedDict

        dm = self._make_mock_attn_mlp_model(num_blocks=26, hidden_dim=16, ffn_dim=24, seed=55)
        torch.manual_seed(56)
        layers: OrderedDict[str, tuple[torch.Tensor, torch.Tensor]] = OrderedDict()
        for b_idx in (20, 24):
            layers[f"blocks.{b_idx}.attn.qkv_proj"] = (torch.randn(4, 16) * 0.25, torch.randn(16, 4) * 0.25)
            layers[f"blocks.{b_idx}.attn.out_proj"] = (torch.randn(4, 16) * 0.25, torch.randn(16, 4) * 0.25)
            layers[f"blocks.{b_idx}.mlp.fc1"] = (torch.randn(4, 16) * 0.25, torch.randn(24, 4) * 0.25)
            layers[f"blocks.{b_idx}.mlp.fc2"] = (torch.randn(4, 24) * 0.25, torch.randn(16, 4) * 0.25)

        try:
            from h3_continuity import scene_lora

            adapter = scene_lora.SceneLoRAAdapter(layers=layers, rank=4, alpha=4.0)
            comfy_sd = adapter.to_comfy_state_dict()
        except ImportError:
            comfy_sd = {}
            for key, (a_cpu, b_cpu) in layers.items():
                comfy_sd[f"diffusion_model.{key}.lora_down.weight"] = a_cpu.clone()
                comfy_sd[f"diffusion_model.{key}.lora_up.weight"] = b_cpu.clone()
                comfy_sd[f"diffusion_model.{key}.alpha"] = torch.tensor(4.0, dtype=torch.float32)

        with tempfile.TemporaryDirectory() as tmp:
            lora_path = Path(tmp) / "scene_attn_mlp.safetensors"
            save_file(comfy_sd, str(lora_path))

            hooked = lc.apply_seam_continuity_lora(
                dm, strength=0.85, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            self.assertEqual(hooked._sidecar.matched_count, 8)
            self.assertEqual(hooked._sidecar.skipped_count, 0)
            self.assertEqual(set(hooked._sidecar.matched_keys), set(layers.keys()))

            t_tok, frame_rows = 12, 4
            va = 2
            seq_len = va + t_tok * frame_rows
            x = torch.randn(seq_len, 16)
            t_step = torch.tensor([500.0])
            ctx = torch.randn(1, 2, 16)
            dmask = torch.ones(1, 1, t_tok, 2, 2)
            dmask[:, :, :4] = 0.0  # c_tok = 4, seam window covers tokens [2..7]; tokens [0..1] and [8..11] have weight 0

            with torch.no_grad():
                clean_out = dm(x, t_step, ctx, transformer_options={}, t_tok=t_tok, frame_rows=frame_rows)

                # Clip 1 (denoise_mask=None and all-1s) remains bit-identical
                for clip1_mask in (None, torch.ones(1, 1, t_tok, 2, 2)):
                    out_c1 = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=clip1_mask, t_tok=t_tok, frame_rows=frame_rows)
                    self.assertTrue(torch.equal(out_c1, clean_out))

                out_full = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
                # Chunked execution (both attn.qkv_proj and mlp.fc1) matches dense bit-closely
                out_chunked = hooked(
                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows, chunk_size=13
                )
                self.assertTrue(torch.allclose(out_chunked, out_full, rtol=1e-4, atol=1e-5))

                # Text rows [:va], early frozen tokens [0..1], and late post-window tokens [8..11] have zero delta
                seam_start = va + 2 * frame_rows
                seam_end = va + 8 * frame_rows
                self.assertTrue(torch.equal(out_full[:seam_start], clean_out[:seam_start]))
                self.assertTrue(torch.equal(out_full[seam_end:], clean_out[seam_end:]))
                self.assertGreater(float((out_full[seam_start:seam_end] - clean_out[seam_start:seam_end]).abs().max().item()), 1e-4)

                # Prove MLP layers alone actively modify output in seam window (and leave outside seam untouched)
                mlp_only_sd = {k: v for k, v in comfy_sd.items() if ".mlp." in k}
                mlp_path = Path(tmp) / "mlp_only.safetensors"
                save_file(mlp_only_sd, str(mlp_path))
                hooked_mlp = lc.apply_seam_continuity_lora(
                    dm, strength=0.85, path=mlp_path, seam_scoped=True, seam_window_tokens=4
                )
                self.assertEqual(hooked_mlp._sidecar.matched_count, 4)
                out_mlp = hooked_mlp(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
                self.assertTrue(torch.equal(out_mlp[:seam_start], clean_out[:seam_start]))
                self.assertTrue(torch.equal(out_mlp[seam_end:], clean_out[seam_end:]))
                self.assertGreater(float((out_mlp[seam_start:seam_end] - clean_out[seam_start:seam_end]).abs().max().item()), 1e-4)

                # Prove Attn-only differs from Attn+MLP (so MLP layers truly contribute alongside Attn)
                attn_only_sd = {k: v for k, v in comfy_sd.items() if ".attn." in k}
                attn_path = Path(tmp) / "attn_only.safetensors"
                save_file(attn_only_sd, str(attn_path))
                hooked_attn = lc.apply_seam_continuity_lora(
                    dm, strength=0.85, path=attn_path, seam_scoped=True, seam_window_tokens=4
                )
                out_attn = hooked_attn(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
                self.assertGreater(float((out_full[seam_start:seam_end] - out_attn[seam_start:seam_end]).abs().max().item()), 1e-4)

    def test_sidecar_lora_peft_suffixes_prefixes_and_heterogeneous_rank_alpha(self) -> None:
        dm = self._make_mock_attn_mlp_model(num_blocks=26, hidden_dim=16, ffn_dim=24, seed=71)
        torch.manual_seed(72)
        base_specs = [
            ("blocks.20.attn.qkv_proj", 2, 6.0, 16, 16),   # scale = 3.0
            ("blocks.20.attn.out_proj", 4, None, 16, 16),  # default alpha=4.0 -> scale = 1.0
            ("blocks.20.mlp.fc1", 6, 3.0, 16, 24),         # scale = 0.5
            ("blocks.24.mlp.fc2", 3, 9.0, 24, 16),         # scale = 3.0
        ]
        tensors_by_key = {
            key: (torch.randn(r, in_d) * 0.2, torch.randn(out_d, r) * 0.2, alpha)
            for key, r, alpha, in_d, out_d in base_specs
        }

        t_tok, frame_rows = 10, 4
        seq_len = 2 + t_tok * frame_rows
        x = torch.randn(seq_len, 16)
        t_step = torch.tensor([500.0])
        ctx = torch.randn(1, 2, 16)
        dmask = torch.ones(1, 1, t_tok, 2, 2)
        dmask[:, :, :3] = 0.0

        variants = [
            ("comfy", "diffusion_model.", ".lora_down.weight", ".lora_up.weight"),
            ("peft_base_model", "base_model.model.", ".lora_A.weight", ".lora_B.weight"),
            ("peft_transformer_bare", "transformer.", ".lora_A", ".lora_B"),
            ("peft_unet_dot", "unet.", ".lora.down.weight", ".lora.up.weight"),
            ("unprefixed_underscore", "", "_lora.down.weight", "_lora.up.weight"),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            outputs: dict[str, torch.Tensor] = {}
            for name, prefix, d_sfx, u_sfx in variants:
                sd: dict[str, torch.Tensor] = {}
                for key, (d_w, u_w, alpha) in tensors_by_key.items():
                    sd[f"{prefix}{key}{d_sfx}"] = d_w
                    sd[f"{prefix}{key}{u_sfx}"] = u_w
                    if alpha is not None:
                        sd[f"{prefix}{key}.alpha"] = torch.tensor(float(alpha))
                p = Path(tmp) / f"{name}.safetensors"
                save_file(sd, str(p))
                hooked = lc.apply_seam_continuity_lora(dm, strength=0.75, path=p, seam_scoped=True, seam_window_tokens=4)
                self.assertEqual(hooked._sidecar.matched_count, 4)
                self.assertEqual(hooked._sidecar.skipped_count, 0)
                with torch.no_grad():
                    outputs[name] = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)

            ref_out = outputs["comfy"]
            for name, out in outputs.items():
                self.assertTrue(
                    torch.allclose(out, ref_out, atol=1e-6),
                    f"PEFT/prefix variant {name!r} diverged from ComfyUI reference: max diff={(out - ref_out).abs().max().item()}",
                )

            # Verify heterogeneous per-layer alpha/rank scaling numerically on a single isolated layer
            d_w, u_w, _ = tensors_by_key["blocks.20.mlp.fc1"]
            sd_scaled = {
                "base_model.model.blocks.20.mlp.fc1.lora_A.weight": d_w,
                "base_model.model.blocks.20.mlp.fc1.lora_B.weight": u_w,
                "base_model.model.blocks.20.mlp.fc1.alpha": torch.tensor(12.0),  # rank=6 -> scale=2.0
            }
            p_scaled = Path(tmp) / "hetero_scale.safetensors"
            save_file(sd_scaled, str(p_scaled))
            hooked_unscoped = lc.apply_seam_continuity_lora(dm, strength=0.5, path=p_scaled, seam_scoped=False)
            # Effective scale = 0.5 * (12.0 / 6) = 1.0
            self.assertAlmostEqual(hooked_unscoped._sidecar._targets[0][4], 1.0, places=6)

    def test_sidecar_lora_zero_match_raises_and_partial_match_warns_and_reports_info(self) -> None:
        dm = self._make_mock_attn_mlp_model(num_blocks=26, hidden_dim=16, ffn_dim=24, seed=81)

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Empty / non-LoRA safetensors -> ValueError naming file
            empty_path = Path(tmp) / "empty_bad.safetensors"
            save_file({"unrelated.tensor": torch.zeros(2, 2)}, str(empty_path))
            with self.assertRaises(ValueError) as ctx_empty:
                lc.apply_seam_continuity_lora(dm, strength=1.0, path=empty_path, seam_scoped=True)
            self.assertIn("empty_bad.safetensors", str(ctx_empty.exception))
            self.assertIn("zero", str(ctx_empty.exception).lower())

            # 2. Valid LoRA pairs that match zero submodules on dm -> ValueError naming file
            unmatched_path = Path(tmp) / "wrong_blocks.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.99.attn.qkv_proj.lora_down.weight": torch.randn(4, 16),
                    "diffusion_model.blocks.99.attn.qkv_proj.lora_up.weight": torch.randn(16, 4),
                },
                str(unmatched_path),
            )
            with self.assertRaises(ValueError) as ctx_unmatched:
                lc.apply_seam_continuity_lora(dm, strength=1.0, path=unmatched_path, seam_scoped=True)
            self.assertIn("wrong_blocks.safetensors", str(ctx_unmatched.exception))
            self.assertIn("zero target layers", str(ctx_unmatched.exception).lower())

            # 3. Partial match -> logs a warning and exposes matched/skipped counts
            partial_path = Path(tmp) / "partial_lora.safetensors"
            save_file(
                {
                    "base_model.model.blocks.20.mlp.fc1.lora_A.weight": torch.randn(4, 16) * 0.1,
                    "base_model.model.blocks.20.mlp.fc1.lora_B.weight": torch.randn(24, 4) * 0.1,
                    "base_model.model.blocks.99.mlp.fc1.lora_A.weight": torch.randn(4, 16) * 0.1,
                    "base_model.model.blocks.99.mlp.fc1.lora_B.weight": torch.randn(24, 4) * 0.1,
                    "orphan.unpaired.lora_A.weight": torch.randn(4, 16) * 0.1,
                },
                str(partial_path),
            )
            with self.assertLogs(lc._LOGGER, level="WARNING") as log_cm:
                hooked_partial = lc.apply_seam_continuity_lora(dm, strength=0.8, path=partial_path, seam_scoped=True)
            self.assertEqual(hooked_partial._sidecar.matched_count, 1)
            self.assertEqual(hooked_partial._sidecar.skipped_count, 2)
            self.assertEqual(lc._get_seam_lora_stats(hooked_partial), {"matched": 1, "skipped": 2})
            self.assertTrue(any("partial_lora.safetensors" in msg and "skipped 2" in msg for msg in log_cm.output))

            # 4. If H3C_LearnedContinuity node is registered, verify info includes matched/skipped counts
            if hasattr(lc, "H3C_LearnedContinuity"):
                w_dir = Path(tmp) / "weights"
                w_dir.mkdir(parents=True)
                custom_partial = w_dir / "custom_partial.safetensors"
                custom_partial.write_bytes(partial_path.read_bytes())
                custom_bad = w_dir / "custom_bad.safetensors"
                custom_bad.write_bytes(unmatched_path.read_bytes())
                with mock.patch.object(lc, "WEIGHTS_DIR", w_dir):
                    with self.assertLogs(lc._LOGGER, level="WARNING"):
                        out_partial = lc.H3C_LearnedContinuity.execute(
                            dm,
                            vae=None,
                            enable_vae_calibrator=False,
                            enable_seam_lora=True,
                            lora_weights="custom_partial.safetensors",
                            seam_lora_strength=0.65,
                            seam_scoped=True,
                        )
                    info_str = out_partial.result[2]
                    self.assertIn("matched=1", info_str)
                    self.assertIn("skipped=2", info_str)

                    with self.assertRaises(ValueError) as ctx_node:
                        lc.H3C_LearnedContinuity.execute(
                            dm,
                            vae=None,
                            enable_vae_calibrator=False,
                            enable_seam_lora=True,
                            lora_weights="custom_bad.safetensors",
                            seam_lora_strength=0.65,
                            seam_scoped=True,
                        )
                    self.assertIn("custom_bad.safetensors", str(ctx_node.exception))

    def test_sidecar_lora_validates_linear_dims_and_rejects_incompatible_targets(self) -> None:
        dm = self._make_mock_attn_mlp_model(num_blocks=26, hidden_dim=16, ffn_dim=24, seed=91)
        dm.blocks[20].norm = nn.LayerNorm(16)

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Wrong input width -> bind-time ValueError naming file, layer_key, factor shapes, and target dims
            bad_in_path = Path(tmp) / "wrong_width_in.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.randn(4, 32),
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_up.weight": torch.randn(16, 4),
                },
                str(bad_in_path),
            )
            with self.assertRaises(ValueError) as ctx_in:
                lc.apply_seam_continuity_lora(dm, strength=0.8, path=bad_in_path, seam_scoped=True)
            err_in = str(ctx_in.exception)
            self.assertIn("wrong_width_in.safetensors", err_in)
            self.assertIn("blocks.20.attn.qkv_proj", err_in)
            self.assertIn("(4, 32)", err_in)
            self.assertIn("(16, 4)", err_in)
            self.assertIn("(16, 16)", err_in)

            # 2. Wrong output width -> bind-time ValueError
            bad_out_path = Path(tmp) / "wrong_width_out.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.20.mlp.fc1.lora_down.weight": torch.randn(4, 16),
                    "diffusion_model.blocks.20.mlp.fc1.lora_up.weight": torch.randn(64, 4),
                },
                str(bad_out_path),
            )
            with self.assertRaises(ValueError) as ctx_out:
                lc.apply_seam_continuity_lora(dm, strength=0.8, path=bad_out_path, seam_scoped=True)
            err_out = str(ctx_out.exception)
            self.assertIn("wrong_width_out.safetensors", err_out)
            self.assertIn("blocks.20.mlp.fc1", err_out)
            self.assertIn("(16, 24)", err_out)

            # 3. Non-linear target only -> treated as unmatched/incompatible -> zero-match ValueError
            norm_only_path = Path(tmp) / "norm_only.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.20.norm.lora_down.weight": torch.randn(4, 16),
                    "diffusion_model.blocks.20.norm.lora_up.weight": torch.randn(16, 4),
                },
                str(norm_only_path),
            )
            with self.assertRaises(ValueError) as ctx_norm:
                lc.apply_seam_continuity_lora(dm, strength=0.8, path=norm_only_path, seam_scoped=True)
            self.assertIn("norm_only.safetensors", str(ctx_norm.exception))
            self.assertIn("zero target layers", str(ctx_norm.exception).lower())

            # 4. Non-linear target alongside valid linear target -> skipped with warning
            mixed_path = Path(tmp) / "mixed_norm_linear.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.randn(4, 16) * 0.1,
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_up.weight": torch.randn(16, 4) * 0.1,
                    "diffusion_model.blocks.20.norm.lora_down.weight": torch.randn(4, 16) * 0.1,
                    "diffusion_model.blocks.20.norm.lora_up.weight": torch.randn(16, 4) * 0.1,
                },
                str(mixed_path),
            )
            with self.assertLogs(lc._LOGGER, level="WARNING"):
                hooked_mixed = lc.apply_seam_continuity_lora(dm, strength=0.8, path=mixed_path, seam_scoped=True)
            self.assertEqual(hooked_mixed._sidecar.matched_count, 1)
            self.assertEqual(hooked_mixed._sidecar.skipped_count, 1)
            self.assertIn("blocks.20.norm", hooked_mixed._sidecar.skipped_keys)

            # 5. Quantized linear layer (in_features/out_features with 1D packed weight) binds cleanly
            class _QuantLinearStub(nn.Module):
                def __init__(self, in_features: int, out_features: int) -> None:
                    super().__init__()
                    self.in_features = in_features
                    self.out_features = out_features
                    self.weight = nn.Parameter(torch.zeros(in_features * out_features // 2, dtype=torch.uint8), requires_grad=False)

                def forward(self, x: torch.Tensor) -> torch.Tensor:
                    return torch.zeros(x.shape[0], self.out_features, dtype=x.dtype, device=x.device)

            class _QuantDM(nn.Module):
                def __init__(self) -> None:
                    super().__init__()
                    self.proj = _QuantLinearStub(16, 24)

                def forward(self, x: torch.Tensor, *_args, **_kwargs) -> torch.Tensor:
                    return self.proj(x)

            qdm = _QuantDM()
            q_path = Path(tmp) / "quant_proj.safetensors"
            d_w = torch.randn(4, 16) * 0.2
            u_w = torch.randn(24, 4) * 0.2
            save_file({"proj.lora_down.weight": d_w, "proj.lora_up.weight": u_w}, str(q_path))
            hooked_q = lc.apply_seam_continuity_lora(qdm, strength=1.0, path=q_path, seam_scoped=False)
            self.assertEqual(hooked_q._sidecar.matched_count, 1)
            x_q = torch.randn(5, 16)
            with torch.no_grad():
                out_q = hooked_q(x_q, torch.tensor([500.0]), None)
            expected_q = (x_q @ d_w.T) @ u_w.T
            self.assertTrue(torch.allclose(out_q, expected_q, atol=1e-5))

    def test_sidecar_lora_model_patcher_stats_and_wrapper_lifecycle(self) -> None:
        import copy
        import types

        dm = self._make_mock_attn_mlp_model(num_blocks=26, hidden_dim=16, ffn_dim=24, seed=97)

        class _FakeWrappersMP:
            DIFFUSION_MODEL = "diffusion_model"
            OUTER_SAMPLE = "outer_sample"

        def _fake_add_wrapper_with_key(wrapper_type, key, fn, target, is_model_options=False):
            target.setdefault("transformer_options", {}).setdefault("wrappers", {}).setdefault(wrapper_type, {})[key] = fn

        fake_pe = types.ModuleType("comfy.patcher_extension")
        fake_pe.WrappersMP = _FakeWrappersMP
        fake_pe.add_wrapper_with_key = _fake_add_wrapper_with_key

        fake_sd = types.ModuleType("comfy.sd")

        def _fake_load_lora_for_models(model, clip, lora_sd, strength_model, strength_clip):
            cloned = model.clone()
            cloned.native_lora_applied = (len(lora_sd), float(strength_model))
            return cloned, clip

        fake_sd.load_lora_for_models = _fake_load_lora_for_models

        fake_comfy = types.ModuleType("comfy")
        fake_comfy.patcher_extension = fake_pe
        fake_comfy.sd = fake_sd

        class _FakeModelPatcher:
            def __init__(self, diffusion_model: nn.Module, model_options: dict | None = None) -> None:
                self.model = types.SimpleNamespace(diffusion_model=diffusion_model)
                self.model_options = copy.deepcopy(model_options) if model_options is not None else {}

            def clone(self) -> "_FakeModelPatcher":
                return _FakeModelPatcher(self.model.diffusion_model, copy.deepcopy(self.model_options))

            def add_patches(self, *_args, **_kwargs) -> list:
                return []

        patcher = _FakeModelPatcher(dm)

        with tempfile.TemporaryDirectory() as tmp:
            full_path = Path(tmp) / "mp_full.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.randn(4, 16) * 0.2,
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_up.weight": torch.randn(16, 4) * 0.2,
                    "diffusion_model.blocks.20.mlp.fc1.lora_down.weight": torch.randn(4, 16) * 0.2,
                    "diffusion_model.blocks.20.mlp.fc1.lora_up.weight": torch.randn(24, 4) * 0.2,
                },
                str(full_path),
            )
            partial_path = Path(tmp) / "mp_partial.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.20.mlp.fc1.lora_down.weight": torch.randn(4, 16) * 0.2,
                    "diffusion_model.blocks.20.mlp.fc1.lora_up.weight": torch.randn(24, 4) * 0.2,
                    "diffusion_model.blocks.99.mlp.fc1.lora_down.weight": torch.randn(4, 16) * 0.2,
                    "diffusion_model.blocks.99.mlp.fc1.lora_up.weight": torch.randn(24, 4) * 0.2,
                    "orphan.key.lora_A.weight": torch.randn(4, 16) * 0.2,
                },
                str(partial_path),
            )
            zero_path = Path(tmp) / "mp_zero.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.99.attn.qkv_proj.lora_down.weight": torch.randn(4, 16) * 0.2,
                    "diffusion_model.blocks.99.attn.qkv_proj.lora_up.weight": torch.randn(16, 4) * 0.2,
                },
                str(zero_path),
            )
            bad_dim_path = Path(tmp) / "mp_bad_dim.safetensors"
            save_file(
                {
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.randn(4, 32) * 0.2,
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_up.weight": torch.randn(16, 4) * 0.2,
                },
                str(bad_dim_path),
            )

            with mock.patch.dict(
                sys.modules,
                {"comfy": fake_comfy, "comfy.patcher_extension": fake_pe, "comfy.sd": fake_sd},
            ):
                # 1. Full match populates cloned.model_options["h3c_seam_lora_stats"] and registers wrappers
                cloned_full = lc.apply_seam_continuity_lora(
                    patcher, strength=0.8, path=full_path, seam_scoped=True, seam_window_tokens=4
                )
                self.assertEqual(cloned_full.model_options.get("h3c_seam_lora_stats"), {"matched": 2, "skipped": 0})
                self.assertEqual(lc._get_seam_lora_stats(cloned_full), {"matched": 2, "skipped": 0})
                self.assertNotIn("h3c_seam_lora_stats", patcher.model_options)

                wrappers = cloned_full.model_options["transformer_options"]["wrappers"]
                dm_wrap = wrappers[_FakeWrappersMP.DIFFUSION_MODEL]["h3c_seam_continuity_lora_v1"]
                outer_wrap = wrappers[_FakeWrappersMP.OUTER_SAMPLE]["h3c_seam_continuity_lora_v1"]

                t_tok, frame_rows = 10, 4
                seq_len = 2 + t_tok * frame_rows
                x = torch.randn(seq_len, 16)
                t_step = torch.tensor([500.0])
                ctx = torch.randn(1, 2, 16)
                dmask = torch.ones(1, 1, t_tok, 2, 2)
                dmask[:, :, :3] = 0.0

                def _executor(xi, ti, ci, topts, **_kw):
                    return dm(xi, ti, ci, transformer_options=topts, t_tok=t_tok, frame_rows=frame_rows)

                with torch.no_grad():
                    clean_out = _executor(x, t_step, ctx, {})
                    out_c1 = dm_wrap(_executor, x, t_step, ctx, {}, denoise_mask=None)
                    self.assertTrue(torch.equal(out_c1, clean_out))
                    out_c2 = outer_wrap(lambda: dm_wrap(_executor, x, t_step, ctx, {}, denoise_mask=dmask))
                    self.assertGreater(float((out_c2 - clean_out).abs().max().item()), 1e-4)

                # 2. Partial match logs warning and records matched/skipped in model_options
                with self.assertLogs(lc._LOGGER, level="WARNING") as log_cm:
                    cloned_partial = lc.apply_seam_continuity_lora(
                        patcher, strength=0.8, path=partial_path, seam_scoped=True
                    )
                self.assertEqual(cloned_partial.model_options.get("h3c_seam_lora_stats"), {"matched": 1, "skipped": 2})
                self.assertEqual(lc._get_seam_lora_stats(cloned_partial), {"matched": 1, "skipped": 2})
                self.assertTrue(any("mp_partial.safetensors" in msg for msg in log_cm.output))

                # 3. Zero match raises ValueError
                with self.assertRaises(ValueError) as ctx_zero:
                    lc.apply_seam_continuity_lora(patcher, strength=0.8, path=zero_path, seam_scoped=True)
                self.assertIn("mp_zero.safetensors", str(ctx_zero.exception))

                # 4. Dimension mismatch raises ValueError at bind time
                with self.assertRaises(ValueError) as ctx_dim:
                    lc.apply_seam_continuity_lora(patcher, strength=0.8, path=bad_dim_path, seam_scoped=True)
                self.assertIn("mp_bad_dim.safetensors", str(ctx_dim.exception))
                self.assertIn("blocks.20.attn.qkv_proj", str(ctx_dim.exception))

                # 5. Stale h3c_seam_lora_stats is popped on strength==0 and seam_scoped=False paths
                cloned_zero_str = lc.apply_seam_continuity_lora(
                    cloned_full, strength=0.0, path=full_path, seam_scoped=True
                )
                self.assertNotIn("h3c_seam_lora_stats", cloned_zero_str.model_options)
                self.assertIsNone(lc._get_seam_lora_stats(cloned_zero_str))

                cloned_native = lc.apply_seam_continuity_lora(
                    cloned_full, strength=0.5, path=full_path, seam_scoped=False
                )
                self.assertNotIn("h3c_seam_lora_stats", cloned_native.model_options)
                self.assertIsNone(lc._get_seam_lora_stats(cloned_native))

    def test_lora_keys_edge_cases(self) -> None:
        from h3_continuity import lora_keys

        # 1. Stacked prefixes and trailing .weight
        self.assertEqual(
            lora_keys.normalize_lora_layer_key("  base_model.model.diffusion_model.blocks.0.attn.qkv_proj.weight  "),
            "blocks.0.attn.qkv_proj",
        )
        self.assertEqual(
            lora_keys.normalize_lora_layer_key("transformer.unet.blocks.1.mlp.fc1"),
            "blocks.1.mlp.fc1",
        )

        # 2. get_submodule edge cases
        class _MiniRoot(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.blocks = nn.ModuleList([nn.Linear(4, 4)])
                self.not_a_module = "hello"
                self.tensor_attr = torch.zeros(2, 2)

        root = _MiniRoot()
        self.assertIs(lora_keys.get_submodule(root, "blocks.0"), root.blocks[0])
        self.assertIsNone(lora_keys.get_submodule(root, ""))
        self.assertIsNone(lora_keys.get_submodule(root, "not_a_module"))
        self.assertIsNone(lora_keys.get_submodule(root, "tensor_attr"))
        self.assertIsNone(lora_keys.get_submodule(root, "blocks.5"))
        self.assertIsNone(lora_keys.get_submodule(root, "blocks.²"))

        # 3. linear_dims edge cases
        self.assertEqual(lora_keys.linear_dims(nn.Linear(16, 24)), (16, 24))
        self.assertIsNone(lora_keys.linear_dims(nn.LayerNorm(16)))
        self.assertIsNone(lora_keys.linear_dims(nn.Identity()))
        self.assertIsNone(lora_keys.linear_dims(nn.Conv2d(3, 8, 3)))

        class _Weight2DOnly(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.weight = nn.Parameter(torch.zeros(24, 16))

        class _BoolDims(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.in_features = True
                self.out_features = True

        self.assertEqual(lora_keys.linear_dims(_Weight2DOnly()), (16, 24))
        self.assertIsNone(lora_keys.linear_dims(_BoolDims()))

        # 4. Non-scalar and orphan .alpha go into skipped_keys
        parsed = lora_keys.parse_lora_state_dict(
            {
                "base_model.model.diffusion_model.blocks.0.attn.qkv_proj.lora_A.weight": torch.randn(4, 16),
                "base_model.model.diffusion_model.blocks.0.attn.qkv_proj.lora_B.weight": torch.randn(16, 4),
                "base_model.model.diffusion_model.blocks.0.attn.qkv_proj.alpha": torch.tensor([4.0, 4.0]),
                "orphan.layer.alpha": torch.tensor(8.0),
                "non_tensor_ignored": "metadata",
            }
        )
        self.assertEqual(list(parsed.layers.keys()), ["blocks.0.attn.qkv_proj"])
        self.assertFalse(parsed.layers["blocks.0.attn.qkv_proj"].has_explicit_alpha)
        self.assertAlmostEqual(parsed.layers["blocks.0.attn.qkv_proj"].alpha, 4.0)
        self.assertIn("base_model.model.diffusion_model.blocks.0.attn.qkv_proj.alpha", parsed.skipped_keys)
        self.assertIn("orphan.layer.alpha", parsed.skipped_keys)

        # 5. Non-finite alpha raises ValueError
        for bad_alpha in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                lora_keys.parse_lora_state_dict(
                    {
                        "blocks.0.attn.qkv_proj.lora_down.weight": torch.randn(4, 16),
                        "blocks.0.attn.qkv_proj.lora_up.weight": torch.randn(16, 4),
                        "blocks.0.attn.qkv_proj.alpha": torch.tensor(bad_alpha),
                    }
                )
            with self.assertRaises(ValueError):
                lora_keys.parse_lora_state_dict(
                    {
                        "blocks.0.attn.qkv_proj.lora_down.weight": torch.randn(4, 16),
                        "blocks.0.attn.qkv_proj.lora_up.weight": torch.randn(16, 4),
                    },
                    default_alpha=bad_alpha,
                )

        # 6. Invalid factor shapes raise ValueError
        bad_shapes = [
            (torch.randn(4), torch.randn(16, 4)),           # 1D down
            (torch.randn(4, 16, 1), torch.randn(16, 4)),    # 3D down
            (torch.randn(0, 16), torch.randn(16, 0)),       # zero rank
            (torch.randn(4, 0), torch.randn(16, 4)),        # zero in_features
            (torch.randn(4, 16), torch.randn(0, 4)),        # zero out_features
            (torch.randn(4, 16), torch.randn(16, 8)),       # mismatched down/up rank
        ]
        for bad_d, bad_u in bad_shapes:
            with self.assertRaises(ValueError):
                lora_keys.parse_lora_state_dict(
                    {
                        "blocks.0.attn.qkv_proj.lora_down.weight": bad_d,
                        "blocks.0.attn.qkv_proj.lora_up.weight": bad_u,
                    }
                )

    def test_clear_device_caches_flushes_replicas_and_runners_while_preserving_cpu_singletons(self) -> None:
        lc.clear_weight_caches()
        self.addCleanup(lc.clear_weight_caches)

        projector, calibrator = lc.load_vae_roundtrip_calibrator()
        adapter = lc.load_seam_transition_adapter()
        lora_sd = lc.load_seam_continuity_lora_tensors()

        torch.manual_seed(404)
        z_cpu = torch.randn(1, 24, 12, 8, 8, dtype=torch.float32)
        z_meta = torch.empty(1, 24, 12, 8, 8, device="meta")

        ref_rgb = projector.project_rgb(z_cpu)
        ref_cal = calibrator(z_cpu, preserve_prefix_tokens=3)
        ref_seam = adapter(z_cpu, ctx_tok=5)

        # Populate _DEVICE_REPLICAS on non-CPU ("meta") device
        self.assertEqual(projector.project_rgb(z_meta).device.type, "meta")
        self.assertEqual(calibrator(z_meta, preserve_prefix_tokens=3).device.type, "meta")
        self.assertEqual(adapter(z_meta, ctx_tok=5).device.type, "meta")
        self.assertIn(projector, lc._DEVICE_REPLICAS)
        self.assertIn(calibrator, lc._DEVICE_REPLICAS)
        self.assertIn(adapter, lc._DEVICE_REPLICAS)

        with tempfile.TemporaryDirectory() as tmp:
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp), seed=405)
            t_tok, frame_rows = 8, 4
            seq_len = 2 + t_tok * frame_rows
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([300.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            dmask[:, :, :2] = 0.0

            hooked = lc.apply_seam_continuity_lora(
                dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            runner = hooked._sidecar
            with torch.no_grad():
                ref_lora_out = hooked(
                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                )
            self.assertIn("cpu", runner._dev_cache)
            self.assertIn(runner, lc._SIDECAR_RUNNERS)

            # clear_device_caches() clears GPU/device caches but leaves CPU singletons intact
            lc.clear_device_caches()
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
            self.assertEqual(runner._dev_cache, {})
            self.assertIsNotNone(lc._CACHED_CALIBRATOR_PAIR)
            assert lc._CACHED_CALIBRATOR_PAIR is not None
            self.assertIs(lc._CACHED_CALIBRATOR_PAIR[0], projector)
            self.assertIs(lc._CACHED_CALIBRATOR_PAIR[1], calibrator)
            self.assertIs(lc._CACHED_SEAM_ADAPTER, adapter)
            self.assertIs(lc._CACHED_SEAM_LORA, lora_sd)

            # Reloading cached singletons returns the same objects without disk reads
            with mock.patch.object(lc, "load_file", side_effect=AssertionError("unexpected disk read")):
                p2, c2 = lc.load_vae_roundtrip_calibrator()
                a2 = lc.load_seam_transition_adapter()
                l2 = lc.load_seam_continuity_lora_tensors()
            self.assertIs(p2, projector)
            self.assertIs(c2, calibrator)
            self.assertIs(a2, adapter)
            self.assertIs(l2, lora_sd)

            # Subsequent calls lazily re-materialize device replicas with identical numerical output
            self.assertEqual(projector.project_rgb(z_meta).device.type, "meta")
            self.assertIn(projector, lc._DEVICE_REPLICAS)
            self.assertTrue(torch.equal(projector.project_rgb(z_cpu), ref_rgb))
            self.assertTrue(torch.equal(calibrator(z_cpu, preserve_prefix_tokens=3), ref_cal))
            self.assertTrue(torch.equal(adapter(z_cpu, ctx_tok=5), ref_seam))
            with torch.no_grad():
                re_lora_out = hooked(
                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                )
            self.assertTrue(torch.equal(re_lora_out, ref_lora_out))
            self.assertIn("cpu", runner._dev_cache)

            # clear_weight_caches() clears both CPU singletons and device caches
            lc.clear_weight_caches()
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
            self.assertEqual(runner._dev_cache, {})
            self.assertIsNone(lc._CACHED_CALIBRATOR_PAIR)
            self.assertIsNone(lc._CACHED_SEAM_ADAPTER)
            self.assertIsNone(lc._CACHED_SEAM_LORA)

            # Weak-ref tracking does not retain deleted runners
            runner_ref = weakref.ref(runner)
            del runner
            del hooked
            gc.collect()
            self.assertIsNone(runner_ref())
            lc.clear_device_caches()

    def test_custom_path_lru_caches_preserve_cpu_identity_device_replicas_and_wrapper_reuse(self) -> None:
        lc.clear_weight_caches()
        self.addCleanup(lc.clear_weight_caches)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cal_path = lc.save_vae_calibrator_bundle(
                lc.PhasePhotometricProjector(hidden_dim=16),
                lc.H3LatentRoundtripCalibrator(hidden_channels=16),
                path=tmp_dir / "custom_cal.safetensors",
            )
            adapter_path = lc.save_seam_transition_adapter(
                lc.H3SeamTransitionAdapter(window_tokens=6, rank_channels=16),
                path=tmp_dir / "custom_adapter.safetensors",
            )
            _, lora_path = self._make_mock_16proj_model_and_lora(tmp_dir, seed=409)

            p1, c1 = lc.load_vae_roundtrip_calibrator(path=cal_path)
            a1 = lc.load_seam_transition_adapter(path=adapter_path)
            l1 = lc.load_seam_continuity_lora_tensors(path=lora_path)

            with mock.patch.object(lc, "load_file", side_effect=AssertionError("unexpected disk read")):
                p2, c2 = lc.load_vae_roundtrip_calibrator(path=cal_path)
                a2 = lc.load_seam_transition_adapter(path=adapter_path)
                l2 = lc.load_seam_continuity_lora_tensors(path=lora_path)
            self.assertIs(p2, p1)
            self.assertIs(c2, c1)
            self.assertIs(a2, a1)
            self.assertIs(l2, l1)

            z_meta = torch.empty(1, 24, 12, 8, 8, device="meta")
            _ = c1(z_meta, preserve_prefix_tokens=3)
            _ = a1(z_meta, ctx_tok=5)
            self.assertIn(c1, lc._DEVICE_REPLICAS)
            self.assertIn(a1, lc._DEVICE_REPLICAS)

            with mock.patch.object(lc.copy, "deepcopy", side_effect=AssertionError("unexpected deepcopy")):
                _ = lc.load_vae_roundtrip_calibrator(path=cal_path)[1](z_meta, preserve_prefix_tokens=3)
                _ = lc.load_seam_transition_adapter(path=adapter_path)(z_meta, ctx_tok=5)

            raw_vae = SimpleNamespace(encode=lambda x: x, decode=lambda x: x)
            w1 = lc.wrap_vae_with_calibrator(raw_vae, strength=0.8, abs_offset=0, path=cal_path)
            with mock.patch.object(lc, "load_file", side_effect=AssertionError("unexpected disk read")):
                w2 = lc.wrap_vae_with_calibrator(w1, strength=0.8, abs_offset=0, path=cal_path)
            self.assertIs(w2, w1)

            lc.save_vae_calibrator_bundle(
                lc.PhasePhotometricProjector(hidden_dim=16),
                lc.H3LatentRoundtripCalibrator(hidden_channels=16),
                path=cal_path,
            )
            w3 = lc.wrap_vae_with_calibrator(w1, strength=0.8, abs_offset=0, path=cal_path)
            self.assertIsNot(w3, w1)
            self.assertIs(w3._vae, raw_vae)
            self.assertIsNot(w3._calibrator, w1._calibrator)

    def test_apply_seam_continuity_lora_outer_sample_clears_cache_on_completion_and_error(self) -> None:
        import copy
        import types

        # Provide a lightweight comfy.patcher_extension stub when ComfyUI isn't installed in the test env
        fake_comfy = sys.modules.get("comfy")
        fake_pe = sys.modules.get("comfy.patcher_extension")
        patches: dict[str, Any] = {}
        if fake_pe is None:
            if fake_comfy is None:
                fake_comfy = types.ModuleType("comfy")
                fake_comfy.__path__ = []  # type: ignore[attr-defined]
                patches["comfy"] = fake_comfy
            fake_pe = types.ModuleType("comfy.patcher_extension")

            class _WrappersMP:
                DIFFUSION_MODEL = "diffusion_model"
                OUTER_SAMPLE = "outer_sample"

            def _add_wrapper_with_key(w_type: str, key: str, wrapper: Any, options: dict[str, Any], is_model_options: bool = False) -> None:
                target = options.setdefault("transformer_options", {}) if is_model_options else options
                wrappers = target.setdefault("wrappers", {}).setdefault(w_type, {})
                wrappers.setdefault(key, []).append(wrapper)

            fake_pe.WrappersMP = _WrappersMP  # type: ignore[attr-defined]
            fake_pe.add_wrapper_with_key = _add_wrapper_with_key  # type: ignore[attr-defined]
            patches["comfy.patcher_extension"] = fake_pe

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, patches):
            import comfy.patcher_extension as pe

            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp), seed=406)
            t_tok, frame_rows = 8, 4
            seq_len = 2 + t_tok * frame_rows
            torch.manual_seed(407)
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([250.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            dmask[:, :, :2] = 0.0

            class _StubModelPatcher:
                def __init__(self, diffusion_model: nn.Module, model_options: dict[str, Any] | None = None):
                    self.model = SimpleNamespace(diffusion_model=diffusion_model)
                    self.model_options: dict[str, Any] = copy.deepcopy(model_options) if model_options is not None else {}

                def clone(self) -> "_StubModelPatcher":
                    return _StubModelPatcher(self.model.diffusion_model, self.model_options)

            patcher = _StubModelPatcher(dm)
            patched = lc.apply_seam_continuity_lora(
                patcher, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            wrappers = patched.model_options["transformer_options"]["wrappers"]
            dm_wrapper = wrappers[pe.WrappersMP.DIFFUSION_MODEL]["h3c_seam_continuity_lora_v1"][0]
            outer_wrapper = wrappers[pe.WrappersMP.OUTER_SAMPLE]["h3c_seam_continuity_lora_v1"][0]

            # Retrieve the runner created for this patched model via closure / registry
            runner = next(
                r for r in list(lc._SIDECAR_RUNNERS)
                if any(t[0] is dm.blocks[lc.SEAM_LORA_BLOCKS[0]].attn.qkv_proj for t in r._targets)
            )
            tracked_ids = {id(t[2]) for t in runner._targets} | {id(t[3]) for t in runner._targets}
            orig_to = torch.Tensor.to
            transfer_count = 0

            def _counting_to(tensor_self: torch.Tensor, *args: Any, **kwargs: Any):
                nonlocal transfer_count
                if id(tensor_self) in tracked_ids:
                    transfer_count += 1
                return orig_to(tensor_self, *args, **kwargs)

            def _dm_executor(x_in, t_in, c_in, t_opts, minimax_payload=None, denoise_mask=None, audio_denoise_mask=None, **kw):
                return dm(x_in, t_in, c_in, transformer_options=t_opts, t_tok=t_tok, frame_rows=frame_rows)

            # 1. Normal OUTER_SAMPLE completion: weights stay cached across steps, then clear on exit
            step_outputs: list[torch.Tensor] = []
            with torch.no_grad(), mock.patch.object(torch.Tensor, "to", _counting_to):
                def _run_three_steps(*_args: Any, **_kwargs: Any) -> torch.Tensor:
                    for step_idx in range(3):
                        out = dm_wrapper(_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                        step_outputs.append(out)
                        # Cache stays populated during active sampling steps
                        self.assertIn("cpu", runner._dev_cache)
                        if step_idx == 0:
                            self.assertEqual(transfer_count, 32)
                        else:
                            # Zero extra transfers on subsequent steps within the same outer sample
                            self.assertEqual(transfer_count, 32)
                    return step_outputs[-1]

                res = outer_wrapper(_run_three_steps, "arg1", kw="val")
                self.assertTrue(torch.equal(res, step_outputs[0]))
                self.assertEqual(runner._dev_cache, {})

                # 2. Aborted/raising OUTER_SAMPLE run: cache clears before exception propagates
                def _run_then_fail(*_args: Any, **_kwargs: Any) -> Any:
                    _ = dm_wrapper(_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                    self.assertIn("cpu", runner._dev_cache)
                    raise RuntimeError("user cancelled sampling")

                with self.assertRaisesRegex(RuntimeError, "user cancelled sampling"):
                    outer_wrapper(_run_then_fail)
                self.assertEqual(runner._dev_cache, {})

                # 3. Subsequent OUTER_SAMPLE run lazily re-materializes and matches numerically
                def _run_again(*_args: Any, **_kwargs: Any) -> torch.Tensor:
                    out = dm_wrapper(_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                    self.assertIn("cpu", runner._dev_cache)
                    return out

                res_again = outer_wrapper(_run_again)
                self.assertTrue(torch.equal(res_again, step_outputs[0]))
                self.assertEqual(runner._dev_cache, {})

    def test_comfy_unload_hook_and_studio_vram_handoff_clear_device_caches(self) -> None:
        import asyncio
        import types

        lc.clear_weight_caches()
        self.addCleanup(lc.clear_weight_caches)

        projector, _ = lc.load_vae_roundtrip_calibrator()
        z_meta = torch.empty(1, 24, 10, 4, 4, device="meta")

        # 1. install_comfy_unload_hook wraps unload_all_models idempotently and clears on normal + raising calls
        unload_calls = 0

        def _fake_unload() -> str:
            nonlocal unload_calls
            unload_calls += 1
            return "unloaded"

        fake_mm = types.SimpleNamespace(unload_all_models=_fake_unload)
        self.assertTrue(lc.install_comfy_unload_hook(fake_mm))
        wrapped_once = fake_mm.unload_all_models
        self.assertTrue(lc.install_comfy_unload_hook(fake_mm))
        self.assertIs(fake_mm.unload_all_models, wrapped_once)

        _ = projector.project_rgb(z_meta)
        self.assertIn(projector, lc._DEVICE_REPLICAS)
        self.assertEqual(fake_mm.unload_all_models(), "unloaded")
        self.assertEqual(unload_calls, 1)
        self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
        self.assertIsNotNone(lc._CACHED_CALIBRATOR_PAIR)

        def _failing_unload() -> None:
            raise RuntimeError("unload boom")

        fake_mm_fail = types.SimpleNamespace(unload_all_models=_failing_unload)
        self.assertTrue(lc.install_comfy_unload_hook(fake_mm_fail))
        _ = projector.project_rgb(z_meta)
        self.assertIn(projector, lc._DEVICE_REPLICAS)
        with self.assertRaisesRegex(RuntimeError, "unload boom"):
            fake_mm_fail.unload_all_models()
        self.assertEqual(len(lc._DEVICE_REPLICAS), 0)

        # 2. Studio VRAM handoff (story_vram.hold & image_descriptions cleanup) clears learned_continuity device caches
        stub_mods: dict[str, Any] = {}
        if "folder_paths" not in sys.modules:
            fake_fp = types.ModuleType("folder_paths")
            fake_fp.get_user_directory = lambda: tempfile.gettempdir()  # type: ignore[attr-defined]
            fake_fp.get_output_directory = lambda: tempfile.gettempdir()  # type: ignore[attr-defined]
            fake_fp.get_input_directory = lambda: tempfile.gettempdir()  # type: ignore[attr-defined]
            fake_fp.get_temp_directory = lambda: tempfile.gettempdir()  # type: ignore[attr-defined]
            stub_mods["folder_paths"] = fake_fp

        with mock.patch.dict(sys.modules, stub_mods):
            from h3_continuity import story_vram

            events: list[str] = []
            turn = story_vram.Turn()
            turn.over.set()
            story_vram.TURNS["test-vram-cleanup"] = turn
            self.addCleanup(lambda: story_vram.TURNS.pop("test-vram-cleanup", None))

            _ = projector.project_rgb(z_meta)
            self.assertIn(projector, lc._DEVICE_REPLICAS)

            handoff_mm = types.ModuleType("comfy.model_management")
            handoff_mm.unload_all_models = lambda: events.append("unload_all_models")  # type: ignore[attr-defined]
            handoff_mm.soft_empty_cache = lambda: events.append(  # type: ignore[attr-defined]
                f"soft_empty_cache:replicas={len(lc._DEVICE_REPLICAS)}"
            )
            handoff_mm.throw_exception_if_processing_interrupted = lambda: None  # type: ignore[attr-defined]
            handoff_comfy = types.ModuleType("comfy")
            handoff_comfy.model_management = handoff_mm  # type: ignore[attr-defined]

            with mock.patch.dict(sys.modules, {"comfy": handoff_comfy, "comfy.model_management": handoff_mm}):
                asyncio.run(story_vram.hold("test-vram-cleanup"))

            self.assertEqual(events, ["unload_all_models", "soft_empty_cache:replicas=0"])
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
            self.assertIsNotNone(lc._CACHED_CALIBRATOR_PAIR)

            # 3. Local continuity vision cleanup (image_descriptions._run_local_textgen_vl) when ComfyUI deps exist
            try:
                from h3_continuity import image_descriptions
            except ImportError:
                image_descriptions = None

            if image_descriptions is not None:
                events.clear()
                _ = projector.project_rgb(z_meta)
                self.assertIn(projector, lc._DEVICE_REPLICAS)

                vision_turn = story_vram.Turn()
                vision_turn.owns_gpu.set()

                fake_nodes = types.ModuleType("nodes")
                fake_nodes.NODE_CLASS_MAPPINGS = {  # type: ignore[attr-defined]
                    "CLIPLoader": SimpleNamespace(execute=lambda **_kw: (object(),)),
                    "TextGenerateV2": SimpleNamespace(execute=lambda **_kw: ("vision ok",)),
                }

                vision_mods = {
                    "comfy": handoff_comfy,
                    "comfy.model_management": handoff_mm,
                    "nodes": fake_nodes,
                }
                with (
                    mock.patch.dict(sys.modules, vision_mods),
                    mock.patch.object(
                        image_descriptions,
                        "_pngs_to_comfy_tensors",
                        return_value=[torch.zeros(1, 4, 4, 3)],
                    ),
                ):
                    res = image_descriptions._run_local_textgen_vl(
                        "qwen3.5_test.safetensors",
                        [b"fake-png"],
                        "sys",
                        "usr",
                        turn=vision_turn,
                    )

                self.assertEqual(res, "vision ok")
                self.assertEqual(events, ["unload_all_models", "soft_empty_cache:replicas=0"])
                self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
                self.assertIsNotNone(lc._CACHED_CALIBRATOR_PAIR)

    def test_clear_device_caches_thread_safety_under_concurrent_access(self) -> None:
        projector, _ = lc.load_vae_roundtrip_calibrator()
        z_meta = torch.empty(1, 24, 10, 4, 4, device="meta")

        with tempfile.TemporaryDirectory() as tmp:
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp), seed=408)
            t_tok, frame_rows = 8, 4
            seq_len = 2 + t_tok * frame_rows
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([200.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            dmask[:, :, :2] = 0.0
            hooked = lc.apply_seam_continuity_lora(
                dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )

            errors: list[BaseException] = []

            def _worker(idx: int) -> None:
                try:
                    with torch.no_grad():
                        for step in range(6):
                            if (idx + step) % 3 == 0:
                                lc.clear_device_caches()
                            elif (idx + step) % 3 == 1:
                                _ = projector.project_rgb(z_meta)
                            else:
                                _ = hooked(
                                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                                )
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errors, [])
            lc.clear_device_caches()
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
            self.assertEqual(hooked._sidecar._dev_cache, {})

    def test_apply_seam_continuity_lora_replaces_wrappers_and_clears_on_zero_or_native(self) -> None:
        import copy
        import types

        fake_comfy = types.ModuleType("comfy")
        fake_comfy.__path__ = []  # type: ignore[attr-defined]
        fake_pe = types.ModuleType("comfy.patcher_extension")

        class _WrappersMP:
            DIFFUSION_MODEL = "diffusion_model"
            OUTER_SAMPLE = "outer_sample"

        def _add_wrapper_with_key(w_type: str, key: str, wrapper: Any, options: dict[str, Any], is_model_options: bool = False) -> None:
            target = options.setdefault("transformer_options", {}) if is_model_options else options
            wrappers = target.setdefault("wrappers", {}).setdefault(w_type, {})
            wrappers.setdefault(key, []).append(wrapper)

        fake_pe.WrappersMP = _WrappersMP  # type: ignore[attr-defined]
        fake_pe.add_wrapper_with_key = _add_wrapper_with_key  # type: ignore[attr-defined]
        fake_comfy.patcher_extension = fake_pe  # type: ignore[attr-defined]

        native_calls: list[float] = []
        fake_sd = types.ModuleType("comfy.sd")

        def _fake_load_lora_for_models(model: Any, clip: Any, lora_sd: Any, strength_model: float, strength_clip: float) -> tuple[Any, Any]:
            native_calls.append(float(strength_model))
            return model.clone(), clip

        fake_sd.load_lora_for_models = _fake_load_lora_for_models  # type: ignore[attr-defined]
        fake_comfy.sd = fake_sd  # type: ignore[attr-defined]

        class _StubModelPatcher:
            def __init__(self, diffusion_model: nn.Module, model_options: dict[str, Any] | None = None):
                self.model = SimpleNamespace(diffusion_model=diffusion_model)
                self.model_options: dict[str, Any] = copy.deepcopy(model_options) if model_options is not None else {}

            def clone(self) -> "_StubModelPatcher":
                return _StubModelPatcher(self.model.diffusion_model, self.model_options)

            def add_patches(self, *_args: Any, **_kwargs: Any) -> list[Any]:
                return []

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(
                sys.modules,
                {"comfy": fake_comfy, "comfy.patcher_extension": fake_pe, "comfy.sd": fake_sd},
            ),
        ):
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp), seed=512)
            t_tok, frame_rows = 8, 4
            seq_len = 2 + t_tok * frame_rows
            torch.manual_seed(513)
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([250.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            dmask[:, :, :2] = 0.0

            def _dm_executor(x_in, t_in, c_in, t_opts, minimax_payload=None, denoise_mask=None, audio_denoise_mask=None, **kw):
                return dm(x_in, t_in, c_in, transformer_options=t_opts, t_tok=t_tok, frame_rows=frame_rows)

            def _run_chained(model_patcher: _StubModelPatcher) -> torch.Tensor:
                w_map = model_patcher.model_options.get("transformer_options", {}).get("wrappers", {})
                dm_list = list(w_map.get(_WrappersMP.DIFFUSION_MODEL, {}).get("h3c_seam_continuity_lora_v1", []))
                fn = _dm_executor
                for w in reversed(dm_list):
                    prev = fn
                    fn = lambda x_i, t_i, c_i, to_i, _w=w, _p=prev, **kw: _w(_p, x_i, t_i, c_i, to_i, **kw)
                return fn(x, t_step, ctx, {}, denoise_mask=dmask)

            patcher = _StubModelPatcher(dm)
            patched_first = lc.apply_seam_continuity_lora(
                patcher, strength=0.5, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            patched_second = lc.apply_seam_continuity_lora(
                patched_first, strength=1.25, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            patched_fresh = lc.apply_seam_continuity_lora(
                patcher, strength=1.25, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )

            # Repeated sidecar application replaces wrappers rather than stacking
            w2 = patched_second.model_options["transformer_options"]["wrappers"]
            self.assertEqual(len(w2[_WrappersMP.DIFFUSION_MODEL]["h3c_seam_continuity_lora_v1"]), 1)
            self.assertEqual(len(w2[_WrappersMP.OUTER_SAMPLE]["h3c_seam_continuity_lora_v1"]), 1)
            # Parent models remain untouched
            self.assertEqual(patcher.model_options, {})
            w1 = patched_first.model_options["transformer_options"]["wrappers"]
            self.assertEqual(len(w1[_WrappersMP.DIFFUSION_MODEL]["h3c_seam_continuity_lora_v1"]), 1)
            self.assertIsNot(
                w1[_WrappersMP.DIFFUSION_MODEL]["h3c_seam_continuity_lora_v1"][0],
                w2[_WrappersMP.DIFFUSION_MODEL]["h3c_seam_continuity_lora_v1"][0],
            )
            with torch.no_grad():
                out_second = _run_chained(patched_second)
                out_fresh = _run_chained(patched_fresh)
            self.assertTrue(torch.equal(out_second, out_fresh))

            # Zero-strength override clears inherited wrappers and stats without mutating parent
            cleared = lc.apply_seam_continuity_lora(
                patched_second, strength=0.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            w_cleared = cleared.model_options["transformer_options"]["wrappers"]
            self.assertNotIn("h3c_seam_continuity_lora_v1", w_cleared[_WrappersMP.DIFFUSION_MODEL])
            self.assertNotIn("h3c_seam_continuity_lora_v1", w_cleared[_WrappersMP.OUTER_SAMPLE])
            self.assertNotIn("h3c_seam_lora_stats", cleared.model_options)
            self.assertIn("h3c_seam_continuity_lora_v1", w2[_WrappersMP.DIFFUSION_MODEL])

            # Zero-strength on model_options without transformer_options/wrappers is a safe no-op
            cleared_empty = lc.apply_seam_continuity_lora(patcher, strength=0.0, path=lora_path, seam_scoped=True)
            self.assertEqual(cleared_empty.model_options, {})
            self.assertEqual(patcher.model_options, {})

            # Native LoRA path clears inherited sidecar wrappers and stats
            native = lc.apply_seam_continuity_lora(
                patched_second, strength=0.75, path=lora_path, seam_scoped=False
            )
            self.assertEqual(native_calls, [0.75])
            w_native = native.model_options["transformer_options"]["wrappers"]
            self.assertNotIn("h3c_seam_continuity_lora_v1", w_native[_WrappersMP.DIFFUSION_MODEL])
            self.assertNotIn("h3c_seam_continuity_lora_v1", w_native[_WrappersMP.OUTER_SAMPLE])
            self.assertNotIn("h3c_seam_lora_stats", native.model_options)

            # Raw nn.Module / _HookedDiffusionModule unwraps instead of stacking and unwraps on zero-strength
            hooked_1 = lc.apply_seam_continuity_lora(
                dm, strength=0.5, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            self.assertIsInstance(hooked_1, lc._HookedDiffusionModule)
            self.assertIs(hooked_1.inner, dm)

            hooked_2 = lc.apply_seam_continuity_lora(
                hooked_1, strength=1.25, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            hooked_fresh = lc.apply_seam_continuity_lora(
                dm, strength=1.25, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            self.assertIsInstance(hooked_2, lc._HookedDiffusionModule)
            self.assertIs(hooked_2.inner, dm)
            with torch.no_grad():
                h_out_2 = hooked_2(
                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                )
                h_out_fresh = hooked_fresh(
                    x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows
                )
            self.assertTrue(torch.equal(h_out_2, h_out_fresh))

            unwrapped = lc.apply_seam_continuity_lora(
                hooked_2, strength=0.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            self.assertIs(unwrapped, dm)

    def test_apply_seam_continuity_lora_nested_outer_sample_depth_and_direct_dm_cleanup(self) -> None:
        import copy
        import types

        fake_comfy = types.ModuleType("comfy")
        fake_comfy.__path__ = []  # type: ignore[attr-defined]
        fake_pe = types.ModuleType("comfy.patcher_extension")

        class _WrappersMP:
            DIFFUSION_MODEL = "diffusion_model"
            OUTER_SAMPLE = "outer_sample"

        def _add_wrapper_with_key(w_type: str, key: str, wrapper: Any, options: dict[str, Any], is_model_options: bool = False) -> None:
            target = options.setdefault("transformer_options", {}) if is_model_options else options
            wrappers = target.setdefault("wrappers", {}).setdefault(w_type, {})
            wrappers.setdefault(key, []).append(wrapper)

        fake_pe.WrappersMP = _WrappersMP  # type: ignore[attr-defined]
        fake_pe.add_wrapper_with_key = _add_wrapper_with_key  # type: ignore[attr-defined]
        fake_comfy.patcher_extension = fake_pe  # type: ignore[attr-defined]

        class _StubModelPatcher:
            def __init__(self, diffusion_model: nn.Module, model_options: dict[str, Any] | None = None):
                self.model = SimpleNamespace(diffusion_model=diffusion_model)
                self.model_options: dict[str, Any] = copy.deepcopy(model_options) if model_options is not None else {}

            def clone(self) -> "_StubModelPatcher":
                return _StubModelPatcher(self.model.diffusion_model, self.model_options)

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.patcher_extension": fake_pe}),
        ):
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp), seed=520)
            t_tok, frame_rows = 8, 4
            seq_len = 2 + t_tok * frame_rows
            torch.manual_seed(521)
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([250.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            dmask[:, :, :2] = 0.0

            patched = lc.apply_seam_continuity_lora(
                _StubModelPatcher(dm), strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            wrappers = patched.model_options["transformer_options"]["wrappers"]
            dm_wrapper = wrappers[_WrappersMP.DIFFUSION_MODEL]["h3c_seam_continuity_lora_v1"][0]
            outer_wrapper = wrappers[_WrappersMP.OUTER_SAMPLE]["h3c_seam_continuity_lora_v1"][0]

            runner = next(
                r for r in list(lc._SIDECAR_RUNNERS)
                if any(t[0] is dm.blocks[lc.SEAM_LORA_BLOCKS[0]].attn.qkv_proj for t in r._targets)
            )
            tracked_ids = {id(t[2]) for t in runner._targets} | {id(t[3]) for t in runner._targets}
            orig_to = torch.Tensor.to
            transfer_count = 0

            def _counting_to(tensor_self: torch.Tensor, *args: Any, **kwargs: Any):
                nonlocal transfer_count
                if id(tensor_self) in tracked_ids:
                    transfer_count += 1
                return orig_to(tensor_self, *args, **kwargs)

            def _dm_executor(x_in, t_in, c_in, t_opts, minimax_payload=None, denoise_mask=None, audio_denoise_mask=None, **kw):
                return dm(x_in, t_in, c_in, transformer_options=t_opts, t_tok=t_tok, frame_rows=frame_rows)

            with torch.no_grad(), mock.patch.object(torch.Tensor, "to", _counting_to):
                # 1. Nested OUTER_SAMPLE retains _dev_cache across inner exit and clears only on outermost exit
                def _outer_nested() -> torch.Tensor:
                    out1 = dm_wrapper(_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                    self.assertIn("cpu", runner._dev_cache)
                    self.assertEqual(transfer_count, 32)

                    def _inner() -> torch.Tensor:
                        out_in = dm_wrapper(_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                        self.assertIn("cpu", runner._dev_cache)
                        self.assertEqual(transfer_count, 32)
                        return out_in

                    out2 = outer_wrapper(_inner)
                    self.assertTrue(torch.equal(out2, out1))
                    # Inner exit must NOT clear cache while outer sample is still active
                    self.assertIn("cpu", runner._dev_cache)

                    out3 = dm_wrapper(_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                    self.assertTrue(torch.equal(out3, out1))
                    self.assertEqual(transfer_count, 32)
                    return out3

                ref_out = outer_wrapper(_outer_nested)
                self.assertEqual(runner._dev_cache, {})

                # 2. Direct DIFFUSION_MODEL call outside OUTER_SAMPLE clears _dev_cache on normal return
                direct_out = dm_wrapper(_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                self.assertTrue(torch.equal(direct_out, ref_out))
                self.assertEqual(runner._dev_cache, {})

                # 3. Direct DIFFUSION_MODEL call outside OUTER_SAMPLE clears _dev_cache on exception
                def _failing_dm_executor(*_args: Any, **_kwargs: Any) -> Any:
                    raise RuntimeError("direct dm failure")

                with self.assertRaisesRegex(RuntimeError, "direct dm failure"):
                    dm_wrapper(_failing_dm_executor, x, t_step, ctx, {}, denoise_mask=dmask)
                self.assertEqual(runner._dev_cache, {})

    def test_install_comfy_unload_hook_wraps_free_memory_idempotently(self) -> None:
        import types

        lc.clear_weight_caches()
        self.addCleanup(lc.clear_weight_caches)

        projector, _ = lc.load_vae_roundtrip_calibrator()
        z_meta = torch.empty(1, 24, 10, 4, 4, device="meta")

        with tempfile.TemporaryDirectory() as tmp:
            dm, lora_path = self._make_mock_16proj_model_and_lora(Path(tmp), seed=530)
            t_tok, frame_rows = 8, 4
            seq_len = 2 + t_tok * frame_rows
            x = torch.randn(seq_len, 32, dtype=torch.float32)
            t_step = torch.tensor([250.0])
            ctx = torch.randn(1, 2, 32)
            dmask = torch.ones(1, 1, t_tok, 2, 2, dtype=torch.float32)
            dmask[:, :, :2] = 0.0
            hooked = lc.apply_seam_continuity_lora(
                dm, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )

            free_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

            def _fake_unload() -> str:
                return "unloaded"

            def _fake_free_memory(*args: Any, **kwargs: Any) -> str:
                free_calls.append((args, kwargs))
                return "freed"

            fake_mm = types.SimpleNamespace(
                unload_all_models=_fake_unload,
                free_memory=_fake_free_memory,
            )
            self.assertTrue(lc.install_comfy_unload_hook(fake_mm))
            wrapped_unload = fake_mm.unload_all_models
            wrapped_free = fake_mm.free_memory
            # Idempotent re-installation
            self.assertTrue(lc.install_comfy_unload_hook(fake_mm))
            self.assertIs(fake_mm.unload_all_models, wrapped_unload)
            self.assertIs(fake_mm.free_memory, wrapped_free)

            # free_memory forwards args/return value and evicts both _DEVICE_REPLICAS and sidecar _dev_cache
            _ = projector.project_rgb(z_meta)
            with torch.no_grad():
                _ = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
            self.assertIn(projector, lc._DEVICE_REPLICAS)
            self.assertIn("cpu", hooked._sidecar._dev_cache)

            res = fake_mm.free_memory(1024, "cpu", keep_loaded=[])
            self.assertEqual(res, "freed")
            self.assertEqual(free_calls, [((1024, "cpu"), {"keep_loaded": []})])
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
            self.assertEqual(hooked._sidecar._dev_cache, {})
            self.assertIsNotNone(lc._CACHED_CALIBRATOR_PAIR)

            # Raising free_memory still evicts caches in finally
            def _failing_free(*_args: Any, **_kwargs: Any) -> None:
                raise RuntimeError("free_memory boom")

            fake_mm_fail = types.SimpleNamespace(
                unload_all_models=_fake_unload,
                free_memory=_failing_free,
            )
            self.assertTrue(lc.install_comfy_unload_hook(fake_mm_fail))
            _ = projector.project_rgb(z_meta)
            with torch.no_grad():
                _ = hooked(x, t_step, ctx, transformer_options={}, denoise_mask=dmask, t_tok=t_tok, frame_rows=frame_rows)
            self.assertIn(projector, lc._DEVICE_REPLICAS)
            self.assertIn("cpu", hooked._sidecar._dev_cache)
            with self.assertRaisesRegex(RuntimeError, "free_memory boom"):
                fake_mm_fail.free_memory(512, "cpu")
            self.assertEqual(len(lc._DEVICE_REPLICAS), 0)
            self.assertEqual(hooked._sidecar._dev_cache, {})

            # Minimal double without free_memory still returns True
            minimal_mm = types.SimpleNamespace(unload_all_models=_fake_unload)
            self.assertTrue(lc.install_comfy_unload_hook(minimal_mm))
            self.assertFalse(hasattr(minimal_mm, "free_memory"))


if __name__ == "__main__":
    unittest.main()
