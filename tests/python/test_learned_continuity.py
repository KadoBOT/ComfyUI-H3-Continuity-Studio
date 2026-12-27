"""CPU unit & mathematical invariant tests for Colab-trained MiniMax H3 continuity weights."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path

import torch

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

            # 3. Clip 2 active continuation (protection_source ready, enabled=True): MUST raise Uncacheable for live receipt!
            cont_seg = nodes.SegmentPlan(
                seq_ref,
                39,
                65,
                124,
                (8, 10),
                torch.zeros(1, 24, 12, 8, 10),
                torch.zeros(1, 32, 2, 65),
                protection_source={"status": "ready", "source": {"index": 1, "stem": "seg_0001"}},
            )
            cont_lazy_list = SimpleNamespace(
                output_cache=_OutputCache({"1672": (pos_val, lat_val, seed_val, cont_seg)})
            )
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(_DynPrompt(graph), "9660", "first_pass", key_values, cont_lazy_list)

            # 4. Clip 2 when H3C_ContinuityProtection is explicitly disabled (enabled=False): resolves cleanly!
            import copy
            graph_off = copy.deepcopy(graph)
            graph_off["9858"]["inputs"]["enabled"] = False
            key_off, _ = disk_cache.describe_key(_DynPrompt(graph_off), "9660", "first_pass", key_values, cont_lazy_list)
            self.assertTrue(len(key_off) == 64)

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

        # 4. Validate rc1 continuity workflow JSON (when present on local ComfyUI install):
        # [10302] H3C_ContinuationModel must use stg_mode='context_contrast' so Box 1 / hard cuts pass through at 0 VRAM overhead.
        rc1_wf = Path(r"D:\Projects\ComfyUI_windows_portable\ComfyUI\user\default\workflows\default_workflow_v3.1.0_rc1_continuity.json")
        if rc1_wf.is_file():
            import json
            wf_data = json.loads(rc1_wf.read_text(encoding="utf-8"))
            by_id = {n.get("id"): n for n in wf_data.get("nodes", []) if isinstance(n, dict)}
            self.assertIn(10302, by_id)
            self.assertEqual(by_id[10302].get("widgets_values"), [0.65, "context_contrast", "28", 0.1, 0.38])
            self.assertEqual((by_id[10302].get("widgets_values_named") or {}).get("stg_mode"), "context_contrast")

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


if __name__ == "__main__":
    unittest.main()
