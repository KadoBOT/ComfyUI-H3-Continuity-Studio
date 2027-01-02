"""Rigorous CPU unit tests for CausVid / Diffusion-Forcing Asymmetric Soft-Prefix
Uncertainty Conditioning and Veda-Safe `double_block` Rank-r Subspace Drift Damper.

Tests exercise real `comfy.ldm.minimax.model.MiniMaxH3Model` (`DiTBlock.forward` /
`_mod_gate` in-place `addcmul_` mutation), `MiniMaxH3._denoise_mask_values`,
`ModelPatcher.clone()` immutability, `SamplerCustomAdvanced`, `H3C_Continue`, and
`H3C_SaveSegment`.
"""

from __future__ import annotations

import os
import tempfile
import types
import unittest
from unittest import mock

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.latent_formats
import comfy.model_base
import comfy.model_patcher
import comfy.ops
import comfy.sampler_helpers
import comfy.samplers
import comfy.utils
from comfy.ldm.minimax.model import MiniMaxH3Model, PackedLayout
from comfy.nested_tensor import NestedTensor
from comfy_extras.nodes_custom_sampler import SamplerCustomAdvanced

from h3_continuity import latents, nodes, soft_prefix_subspace as sps, store, timing


def make_tiny_h3_model(*, num_layers: int = 3, hidden_size: int = 256) -> MiniMaxH3Model:
    torch.manual_seed(0)
    model = MiniMaxH3Model(
        hidden_size=hidden_size,
        num_layers=num_layers,
        token_refiner_num_layers=1,
        num_attention_heads=2,
        attention_head_dim=128,
        ffn_hidden_size=64,
        text_dim=64,
        timestep_input_dim=32,
        time_embed_hidden_size=64,
        time_embed_dim=32,
        dtype=torch.float32,
        operations=comfy.ops.disable_weight_init,
    )
    for param in model.parameters():
        torch.nn.init.normal_(param, std=0.15)
    model.rope.inv_freq.copy_(torch.linspace(0.05, 0.95, steps=16))
    return model.requires_grad_(False)


def make_tiny_patcher(*, num_layers: int = 3, hidden_size: int = 256):
    core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
    torch.nn.Module.__init__(core)
    core.diffusion_model = make_tiny_h3_model(num_layers=num_layers, hidden_size=hidden_size)
    core.latent_format = comfy.latent_formats.MiniMaxH3AV()
    core.model_sampling = types.SimpleNamespace(
        audio_scale=3.0,
        shift=12.0,
        audio_shift=3.0,
        noise_scaling=lambda sigma, noise, latent_image, max_denoise=False: (
            sigma * noise + (1.0 - sigma) * latent_image
        ),
        inverse_noise_scaling=lambda sigma, latent: latent,
    )
    core.latent_shapes = None
    return comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))


def make_h3_av_latent(tokens: int = 17, h: int = 4, w: int = 6, *, seed: int = 11) -> dict:
    frames = timing.frames_for_tokens(tokens)
    ticks = timing.ticks_for_frames(frames)
    gen = torch.Generator("cpu").manual_seed(seed)
    video = torch.randn((1, 24, tokens, h, w), generator=gen, dtype=torch.float32)
    audio = torch.randn((1, 32, 2, ticks), generator=gen, dtype=torch.float32)
    return {"samples": NestedTensor((video, audio))}


class RealTinyGuider(comfy.samplers.CFGGuider):
    """Runs real `MiniMaxH3Model.forward` + `OUTER_SAMPLE` wrappers over a multi-step Euler schedule."""

    def __init__(self, model_patcher, text_embeds: torch.Tensor, payload: dict | None = None):
        super().__init__(model_patcher)
        self.text_embeds = text_embeds
        self.extra_payload = payload or {}
        self.step_sigmas: list[float] = []

    def outer_sample(
        self,
        noise,
        latent_image,
        sampler,
        sigmas,
        denoise_mask=None,
        callback=None,
        disable_pbar=False,
        seed=None,
        latent_shapes=None,
    ):
        core = self.model_patcher.model
        core.latent_shapes = latent_shapes
        mask_conds = core._denoise_mask_values(denoise_mask, latent_shapes) if denoise_mask is not None else {}
        v_mask = mask_conds.get("denoise_mask")
        a_mask = mask_conds.get("audio_denoise_mask")

        x_packed = core.process_latent_in(latent_image)
        n_packed = core.process_latent_in(noise)
        if denoise_mask is not None:
            x = x_packed * (1.0 - denoise_mask) + n_packed * denoise_mask
        else:
            x = n_packed.clone()

        topts_base = self.model_options.get("transformer_options", {})
        payload = dict(self.extra_payload, audio_scale=core.audio_scale())

        for step_i in range(len(sigmas) - 1):
            s_cur = float(sigmas[step_i].item())
            s_next = float(sigmas[step_i + 1].item())
            self.step_sigmas.append(s_cur)

            v_cur, a_cur = comfy.utils.unpack_latents(x, latent_shapes)
            topts = dict(topts_base, sample_sigmas=sigmas)
            with torch.no_grad():
                vel_v, vel_a = core.diffusion_model.forward(
                    [v_cur, a_cur],
                    torch.tensor([s_cur * 1000.0]),
                    self.text_embeds,
                    transformer_options=topts,
                    minimax_payload=payload,
                    denoise_mask=v_mask,
                    audio_denoise_mask=a_mask,
                )
            vel_packed = comfy.utils.pack_latents((vel_v, vel_a))[0]
            x0_est = x - s_cur * vel_packed
            if denoise_mask is not None:
                x0_est = x0_est * denoise_mask + x_packed * (1.0 - denoise_mask)
            if callback is not None:
                callback(step_i, x0_est, x, len(sigmas) - 1)
            dt = s_next - s_cur
            x = x + dt * vel_packed
            if denoise_mask is not None:
                x = x * denoise_mask + x_packed * (1.0 - denoise_mask)

        return core.process_latent_out(x)


class SoftPrefixConditioningTests(unittest.TestCase):
    def test_zero_sigma_is_exact_identity_passthrough(self):
        sched = sps.soft_prefix_schedule(12, soft_prefix_sigma=0.0, tail_tokens=3)
        self.assertEqual(tuple(sched.shape), (12,))
        self.assertEqual(float(sched.abs().max().item()), 0.0)

        src = make_h3_av_latent(tokens=17, seed=3)
        tgt = make_h3_av_latent(tokens=22, seed=4)
        src_v, src_a = latents.split_h3_latent(src, "test")
        cont, carried_v, carried_a, _ = latents.build_continuation(tgt, src_v, src_a, 39, True)

        out, cfg = sps.build_soft_prefix_latent(cont, carried_v, soft_prefix_sigma=0.0, tail_tokens=3)
        self.assertIs(out, cont)
        self.assertIsNone(cfg)
        self.assertNotIn(sps.SOFT_PREFIX_META_KEY, cont)

        # H3C_Continue default soft_prefix_sigma=0.0 matches legacy output bit-for-bit.
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1}, src_v, src_a)
        res_default = nodes.H3C_Continue.execute(seq, tgt, "39", True)
        res_zero = nodes.H3C_Continue.execute(
            seq, tgt, "39", True, soft_prefix_sigma=0.0, soft_prefix_tail_tokens=3
        )
        for idx in (0, 1):
            self.assertTrue(torch.equal(res_default.args[0]["samples"].tensors[idx], res_zero.args[0]["samples"].tensors[idx]))
            self.assertTrue(torch.equal(res_default.args[0]["noise_mask"].tensors[idx], res_zero.args[0]["noise_mask"].tensors[idx]))
        self.assertIsNone(res_default.args[3].soft_prefix)
        self.assertIsNone(res_zero.args[3].soft_prefix)
        self.assertEqual(res_default.args[4], res_zero.args[4])

    def test_monotone_tail_ramp_and_leading_anchor_preservation(self):
        sched = sps.soft_prefix_schedule(12, soft_prefix_sigma=0.06, tail_tokens=3)
        self.assertEqual(tuple(sched.shape), (12,))
        # Leading 9 anchor tokens stay strictly frozen at 0.0
        self.assertTrue(torch.equal(sched[:9], torch.zeros(9)))
        # Trailing 3 tokens follow raised-cosine ramp 0.25, 0.75, 1.0 * sigma
        self.assertAlmostEqual(float(sched[9].item()), 0.015, places=6)
        self.assertAlmostEqual(float(sched[10].item()), 0.045, places=6)
        self.assertAlmostEqual(float(sched[11].item()), 0.060, places=6)
        self.assertLess(float(sched[9].item()), float(sched[10].item()))
        self.assertLess(float(sched[10].item()), float(sched[11].item()))

        # When tail_tokens >= prefix_tokens (> 1), at least token 0 remains a clean 0.0 anchor.
        clamped = sps.soft_prefix_schedule(4, soft_prefix_sigma=0.05, tail_tokens=10)
        self.assertEqual(float(clamped[0].item()), 0.0)
        self.assertTrue(all(clamped[i] < clamped[i + 1] for i in range(3)))
        self.assertAlmostEqual(float(clamped[3].item()), 0.05, places=6)

        # Single-token prefix (ctx_tok == 1) assigns soft_prefix_sigma to slot 0.
        single = sps.soft_prefix_schedule(1, soft_prefix_sigma=0.04, tail_tokens=3)
        self.assertAlmostEqual(float(single[0].item()), 0.04, places=6)

        # Empty prefix returns empty schedule.
        empty = sps.soft_prefix_schedule(0, soft_prefix_sigma=0.04, tail_tokens=3)
        self.assertEqual(empty.numel(), 0)

    def test_parameter_validation_rejects_out_of_range_inputs(self):
        for bad_sigma in (-0.001, 0.081, 0.5, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                sps.soft_prefix_schedule(12, soft_prefix_sigma=bad_sigma, tail_tokens=3)
        for bad_tail in (0, -2, 17, False, 2.5):
            with self.assertRaises(ValueError):
                sps.soft_prefix_schedule(12, soft_prefix_sigma=0.04, tail_tokens=bad_tail)

        # Validation fires even on Segment 1 (no carried video yet) so bad widget configs fail fast.
        tgt = make_h3_av_latent(tokens=12, seed=5)
        seq_first = nodes.SequenceRef("seq", "/tmp/seq", 1, None, None, None)
        with self.assertRaises(ValueError):
            nodes.H3C_Continue.execute(seq_first, tgt, "39", True, soft_prefix_sigma=0.2)

    def test_variance_preserving_micro_reg_and_exact_prefix_restoration(self):
        src = make_h3_av_latent(tokens=17, h=8, w=8, seed=21)
        tgt = make_h3_av_latent(tokens=22, h=8, w=8, seed=22)
        src_v, src_a = latents.split_h3_latent(src, "test")
        cont, carried_v, carried_a, _ = latents.build_continuation(tgt, src_v, src_a, 39, True)
        carried_v_orig = carried_v.clone()
        carried_a_orig = carried_a.clone()

        soft_lat, cfg = sps.build_soft_prefix_latent(
            cont,
            carried_v,
            soft_prefix_sigma=0.05,
            tail_tokens=3,
            micro_reg_noise=0.06,
            seed=42,
        )
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.clean_anchor_tokens, 9)
        self.assertEqual(cfg.effective_tail_tokens, 3)
        # Caller's carried_video was never mutated.
        self.assertTrue(torch.equal(carried_v, carried_v_orig))

        soft_v, soft_a = soft_lat["samples"].tensors
        v_mask, a_mask = soft_lat["noise_mask"].tensors
        # Leading 9 prefix tokens remain bit-identical in samples and 0.0 in video_mask.
        self.assertTrue(torch.equal(soft_v[:, :, :9], carried_v_orig[:, :, :9]))
        self.assertEqual(float(v_mask[:, :, :9].abs().max().item()), 0.0)
        # Tail 3 prefix tokens preserve per-(channel, token) spatial mean & variance while perturbing HF.
        self.assertFalse(torch.equal(soft_v[:, :, 9:12], carried_v_orig[:, :, 9:12]))
        mu_before = carried_v_orig[:, :, 9:12].mean(dim=(-2, -1))
        mu_after = soft_v[:, :, 9:12].mean(dim=(-2, -1))
        std_before = carried_v_orig[:, :, 9:12].std(dim=(-2, -1), unbiased=False)
        std_after = soft_v[:, :, 9:12].std(dim=(-2, -1), unbiased=False)
        self.assertTrue(torch.allclose(mu_after, mu_before, atol=1e-5))
        self.assertTrue(torch.allclose(std_after, std_before, atol=1e-4))
        # Generated tokens 12.. remain free (mask == 1.0) and audio mask stays untouched.
        self.assertTrue(torch.equal(v_mask[:, :, 12:], torch.ones_like(v_mask[:, :, 12:])))
        self.assertEqual(float(a_mask[..., : carried_a.shape[-1]].abs().max().item()), 0.0)

        # Simulate post-sample drift across all prefix & audio slots, then restore exact carried prefix.
        drifted_v = soft_v + 0.35 * torch.randn_like(soft_v)
        drifted_a = soft_a + 0.25 * torch.randn_like(soft_a)
        drifted_dict = {"samples": NestedTensor((drifted_v.clone(), drifted_a.clone()))}
        restored_dict = sps.restore_exact_carried_prefix(drifted_dict, carried_v_orig, carried_a_orig)
        rv, ra = restored_dict["samples"].tensors
        self.assertEqual(latents.carried_difference(rv, ra, carried_v_orig, carried_a_orig), 0.0)
        # Generated suffix (12:) preserved untouched from drifted sampler output!
        self.assertTrue(torch.equal(rv[:, :, 12:], drifted_v[:, :, 12:]))
        self.assertTrue(torch.equal(ra[..., carried_a_orig.shape[-1] :], drifted_a[..., carried_a_orig.shape[-1] :]))

        # Also test packed sampler representation with internal=True audio_scale=3.0.
        patcher = make_tiny_patcher()
        core = patcher.model
        shapes = [drifted_v.shape, drifted_a.shape]
        core.latent_shapes = shapes
        packed_drifted = comfy.utils.pack_latents((drifted_v, drifted_a * 3.0))[0]
        packed_restored = sps.restore_exact_carried_prefix(
            packed_drifted,
            carried_v_orig,
            carried_a_orig,
            latent_shapes=shapes,
            core=core,
            internal=True,
        )
        unpacked_v, unpacked_a = comfy.utils.unpack_latents(packed_restored, shapes)
        self.assertTrue(torch.equal(unpacked_v[:, :, :12], carried_v_orig))
        self.assertTrue(torch.equal(unpacked_a[..., : carried_a_orig.shape[-1]], carried_a_orig * 3.0))

    def test_real_minimax_h3_forward_and_save_segment_end_to_end_zero_carry_err(self):
        patcher = make_tiny_patcher()
        core = patcher.model
        src = make_h3_av_latent(tokens=7, h=4, w=6, seed=30)
        tgt = make_h3_av_latent(tokens=12, h=4, w=6, seed=31)
        src_v, src_a = latents.split_h3_latent(src, "test")

        with tempfile.TemporaryDirectory() as tmpdir:
            folder = os.path.join(tmpdir, "soft_seq")
            os.makedirs(folder, exist_ok=True)
            seq = nodes.SequenceRef("soft_seq", folder, 2, {"index": 1, "created": "2026-12-26T00:00:00"}, src_v, src_a)

            frozen_lat, _, _, frozen_plan, _, frozen_model = nodes.H3C_Continue.execute(
                seq, tgt, "22", True, soft_prefix_sigma=0.0
            ).args
            self.assertIsNone(frozen_model)
            soft_lat, _, _, soft_plan, soft_info, soft_model = nodes.H3C_Continue.execute(
                seq, tgt, "22", True, soft_prefix_sigma=0.06, soft_prefix_tail_tokens=3
            ).args
            self.assertIsNone(soft_model)
            self.assertIn("Soft-prefix micro-uncertainty 0.060 on last 3 prefix tokens.", soft_info)
            self.assertIsNotNone(soft_plan.soft_prefix)

            # Verify MiniMaxH3._denoise_mask_values preserves the 3 distinct tail levels on 1/256 grid
            # and changes real MiniMaxH3Model velocity predictions on generated frames.
            shapes = [t.shape for t in soft_lat["samples"].tensors]
            packed_frozen_mask = comfy.utils.pack_latents([
                comfy.sampler_helpers.prepare_mask(m, s, torch.device("cpu"))
                for m, s in zip(frozen_lat["noise_mask"].tensors, shapes)
            ])[0]
            packed_soft_mask = comfy.utils.pack_latents([
                comfy.sampler_helpers.prepare_mask(m, s, torch.device("cpu"))
                for m, s in zip(soft_lat["noise_mask"].tensors, shapes)
            ])[0]
            cond_frozen = core._denoise_mask_values(packed_frozen_mask, shapes)
            cond_soft = core._denoise_mask_values(packed_soft_mask, shapes)

            soft_dm = cond_soft["denoise_mask"][0, 0, :7, 0, 0]
            self.assertTrue(torch.equal(soft_dm[:4], torch.zeros(4)))
            self.assertGreater(float(soft_dm[4].item()), 0.0)
            self.assertLess(float(soft_dm[4].item()), float(soft_dm[5].item()))
            self.assertLess(float(soft_dm[5].item()), float(soft_dm[6].item()))

            text = torch.randn(1, 5, 64)
            v_in, a_in = soft_lat["samples"].tensors
            with torch.no_grad():
                vel_frozen = core.diffusion_model.forward(
                    [v_in.clone(), a_in.clone()],
                    torch.tensor([800.0]),
                    text,
                    denoise_mask=cond_frozen["denoise_mask"],
                    audio_denoise_mask=cond_frozen["audio_denoise_mask"],
                )[0]
                vel_soft = core.diffusion_model.forward(
                    [v_in.clone(), a_in.clone()],
                    torch.tensor([800.0]),
                    text,
                    denoise_mask=cond_soft["denoise_mask"],
                    audio_denoise_mask=cond_soft["audio_denoise_mask"],
                )[0]
            # Generated tokens (7:) receive altered AdaLN/attention conditioning from soft tail uncertainty!
            self.assertGreater(float((vel_soft[:, :, 7:] - vel_frozen[:, :, 7:]).abs().max().item()), 1e-5)

            # Simulate sampler perturbation on tail prefix tokens and save via H3C_SaveSegment:
            # verify H3C_SaveSegment restores bit-exact carried_video (carryErr == 0.0 on disk)
            # AND emits a clear warning that decoded MP4 frames came from drifted prefix tokens.
            sampled_v = v_in.clone()
            sampled_v[:, :, 4:7] += 0.04  # triggers > 1e-3 soft-prefix MP4 mismatch warning!
            sampled_v[:, :, 7:] = torch.randn_like(sampled_v[:, :, 7:])
            sampled_lat = {"samples": NestedTensor((sampled_v, a_in.clone()))}

            with mock.patch("h3_continuity.timeline_api.service.authorize_sequence"):
                save_out = nodes.H3C_SaveSegment.execute(
                    soft_plan, sampled_lat, 24.0, False, 16, images=None, audio=None
                )
            save_msg = save_out.args[0]
            self.assertNotIn("Warning: the carried frames changed", save_msg)
            self.assertIn("Warning: soft-prefix carried tokens drifted before save", save_msg)
            self.assertIn("decoded MP4 frames came from drifted prefix tokens", save_msg)

            manifest = store.load_manifest(folder)
            saved_v, saved_a = store.load_segment_latents(folder, manifest["segments"][-1])
            self.assertEqual(
                latents.carried_difference(saved_v, saved_a, soft_plan.carried_video, soft_plan.carried_audio),
                0.0,
            )


class SubspaceDriftDamperTests(unittest.TestCase):
    def test_anchor_subspace_orthonormality_and_rng_isolation(self):
        # Small exact-SVD path AND large power-iteration+QR path
        for n_rows, d_dim, max_sub in ((48, 96, 512), (320, 256, 180)):
            torch.manual_seed(123)
            rng_before = torch.get_rng_state()
            true_basis = torch.linalg.qr(torch.randn(d_dim, 8))[0]
            coeffs = torch.randn(n_rows, 8) * torch.linspace(5.0, 1.0, 8)
            anchors = coeffs @ true_basis.T + 0.5 + 0.01 * torch.randn(n_rows, d_dim)

            rng_mid = torch.get_rng_state()
            sub = sps.compute_anchor_subspace(anchors, rank=16, max_sample_tokens=max_sub)
            rng_after = torch.get_rng_state()
            # Deterministic sketch must NEVER touch PyTorch's global RNG stream.
            self.assertTrue(torch.equal(rng_mid, rng_after))
            self.assertIsNotNone(sub)
            self.assertEqual(sub.dim, d_dim)
            self.assertEqual(sub.rank, 16)
            self.assertEqual(sub.basis.dtype, torch.float32)

            gram = sub.basis.T @ sub.basis
            eye = torch.eye(sub.rank, dtype=torch.float32)
            self.assertLess(float((gram - eye).abs().max().item()), 1e-5)

        # Single-token anchor (N == 1) yields rank-1 unit vector; zero tensor returns None.
        one = sps.compute_anchor_subspace(torch.arange(1, 33, dtype=torch.float32).unsqueeze(0), rank=16)
        self.assertIsNotNone(one)
        self.assertEqual(one.rank, 1)
        self.assertAlmostEqual(float(one.basis.norm().item()), 1.0, places=5)
        self.assertIsNone(sps.compute_anchor_subspace(torch.zeros(10, 32), rank=8))

    def test_orthogonal_projection_and_out_of_subspace_hf_suppression(self):
        torch.manual_seed(77)
        d_dim, rank = 128, 16
        anchors = torch.randn(64, d_dim)
        sub = sps.compute_anchor_subspace(anchors, rank=rank)
        assert sub is not None
        u_r = sub.basis  # [D, 16]

        # Build generated residuals on a [T=3, hp=4, wp=4, D=128] spatial-temporal patch grid:
        # combine strong in-subspace motion + smooth LF orthogonal drift + sharp HF checkerboard orthogonal spikes.
        t_gen, hp, wp = 3, 4, 4
        m_tok = t_gen * hp * wp
        in_sub_signal = (torch.randn(m_tok, rank) * 2.5) @ u_r.T

        raw_lf = torch.ones(t_gen, hp, wp, d_dim) * torch.randn(1, 1, 1, d_dim)
        _, lf_perp = sps.project_subspace_residual(raw_lf.reshape(m_tok, d_dim), sub)

        checker = torch.zeros(t_gen, hp, wp, d_dim)
        checker[:, ::2, ::2, :] = 3.0
        checker[:, 1::2, 1::2, :] = -3.0
        checker[:, ::2, 1::2, :] = -3.0
        checker[:, 1::2, ::2, :] = 3.0
        _, hf_perp = sps.project_subspace_residual(checker.reshape(m_tok, d_dim), sub)

        delta_h = in_sub_signal + 0.5 * lf_perp + hf_perp

        # 1. Verify exact projection orthogonality U_r^T (P_{U_r^perp} delta_h)^T == 0 and Pythagoras
        par, perp = sps.project_subspace_residual(delta_h, sub)
        self.assertTrue(torch.allclose(par + perp, delta_h, atol=1e-5))
        ortho_err = float((u_r.T @ perp.T).abs().max().item())
        self.assertLess(ortho_err, 1e-5)
        self.assertAlmostEqual(
            float(delta_h.pow(2).sum().item()),
            float((par.pow(2).sum() + perp.pow(2).sum()).item()),
            places=2,
        )

        # 2. Verify damping=0.0 is exact identity
        self.assertTrue(torch.equal(sps.damp_orthogonal_residual(delta_h, sub, damping=0.0, hp=hp, wp=wp), delta_h))

        # 3. Verify damping > 0 preserves 100% of in-subspace signal while suppressing perp (HF more than LF)
        damped = sps.damp_orthogonal_residual(delta_h, sub, damping=0.55, hp=hp, wp=wp, lf_ratio=0.4)
        in_sub_diff = float(((damped - delta_h) @ u_r).abs().max().item())
        self.assertLess(in_sub_diff, 1e-5)

        _, damped_perp = sps.project_subspace_residual(damped, sub)
        self.assertLess(float(damped_perp.norm().item()), float(perp.norm().item()) * 0.65)

        # Compare pure-HF vs pure-LF suppression factor at identical initial norm
        lf_unit = lf_perp / lf_perp.norm() * 10.0
        hf_unit = hf_perp / hf_perp.norm() * 10.0
        lf_out = sps.damp_orthogonal_residual(lf_unit, sub, damping=0.50, hp=hp, wp=wp, lf_ratio=0.35)
        hf_out = sps.damp_orthogonal_residual(hf_unit, sub, damping=0.50, hp=hp, wp=wp, lf_ratio=0.35)
        self.assertLess(float(hf_out.norm().item()), float(lf_out.norm().item()))

    def test_real_minimax_h3_inplace_mod_gate_safety_prefix_bit_identity_and_clone_isolation(self):
        """Regression guard for #82: real `MiniMaxH3Model.DiTBlock.forward` mutates `args['img']` in place via
        `_mod_gate` (`x[a:b].addcmul_`). Verify `SubspaceDriftDamper` produces non-zero damping on generated
        tokens while leaving `:ctx_tok` / `ref_img` / `audio` / `text` 100% bit-identical and `base` immutable.
        """
        base = make_tiny_patcher(num_layers=3, hidden_size=256)
        spy_blocks: list[int] = []

        def third_party_patch(args, extra_args):
            spy_blocks.append(int(args["transformer_options"].get("block_index", -1)))
            return extra_args["original_block"](args)

        # Install a third-party patch on block 1 and a Veda-like optimized_attention_override on a working base.
        veda_calls: list[int] = []

        def fake_veda_override(func, q, k, v, heads, **kwargs):
            veda_calls.append(int(q.shape[-2]))
            return func(q, k, v, heads, **kwargs)

        clean_base = base.clone()
        work_base = base.clone()
        work_base.set_model_patch_replace(third_party_patch, "dit", "double_block", 1)
        work_base.model_options.setdefault("transformer_options", {})["optimized_attention_override"] = fake_veda_override

        # Snapshot work_base options before patching to verify strict ModelPatcher.clone() immutability.
        work_dit_before = dict(work_base.model_options["transformer_options"]["patches_replace"]["dit"])
        work_wrappers_before = dict(work_base.model_options["transformer_options"].get("wrappers", {}))

        patched, receipt = sps.apply_subspace_drift_damper(
            work_base,
            rank=8,
            damping=0.60,
            blocks=(1, 2, 47),  # 47 safely ignored on 3-layer tiny_model
        )

        # Base patchers are 100% untouched.
        self.assertEqual(clean_base.model_options.get("transformer_options", {}), {})
        self.assertEqual(work_base.model_options["transformer_options"]["patches_replace"]["dit"], work_dit_before)
        self.assertEqual(work_base.model_options["transformer_options"].get("wrappers", {}), work_wrappers_before)

        # Re-applying apply_subspace_drift_damper unwraps prior _h3c_subspace_damper without stacking duplicates.
        repatched, receipt2 = sps.apply_subspace_drift_damper(
            patched, rank=10, damping=0.65, blocks=(1, 2), collect_diagnostics=True
        )
        dit_rep = repatched.model_options["transformer_options"]["patches_replace"]["dit"]
        self.assertIs(dit_rep[("double_block", 1)].previous, third_party_patch)
        self.assertIsNone(dit_rep[("double_block", 2)].previous)
        self.assertEqual(
            len(repatched.model_options["transformer_options"]["wrappers"]["diffusion_model"][sps.METHOD]),
            1,
        )

        # Run real MiniMaxH3Model forward with ctx_tok = 3 carried prefix tokens out of 6 total video tokens.
        torch.manual_seed(99)
        video = torch.randn(1, 24, 6, 4, 6)
        audio = torch.randn(1, 32, 2, 10)
        text = torch.randn(1, 5, 64)
        mask = torch.ones(1, 1, 6, 4, 6)
        mask[:, :, :3] = 0.0

        # Capture exact post-block-2 hidden states on unpatched vs damped model to prove `:ctx_tok` bit-identity!
        captured_h: dict[str, torch.Tensor] = {}

        def make_observer(tag: str, inner_patch=None):
            def _observe(args, extra_args):
                res = inner_patch(args, extra_args) if inner_patch is not None else extra_args["original_block"](args)
                captured_h[tag] = res["img"].detach().clone()
                return res
            return _observe

        obs_clean = work_base.clone()
        obs_clean.set_model_patch_replace(make_observer("clean"), "dit", "double_block", 2)

        obs_damped = repatched.clone()
        damper_b2 = obs_damped.model_options["transformer_options"]["patches_replace"]["dit"][("double_block", 2)]
        obs_damped.set_model_patch_replace(make_observer("damped", damper_b2), "dit", "double_block", 2)

        with torch.no_grad():
            v_clean, a_clean = obs_clean.model.diffusion_model.forward(
                [video.clone(), audio.clone()],
                torch.tensor([600.0]),
                text,
                transformer_options=dict(obs_clean.model_options["transformer_options"]),
                denoise_mask=mask,
            )
            spy_blocks.clear()
            veda_calls.clear()
            v_damped, a_damped = obs_damped.model.diffusion_model.forward(
                [video.clone(), audio.clone()],
                torch.tensor([600.0]),
                text,
                transformer_options=dict(obs_damped.model_options["transformer_options"]),
                denoise_mask=mask,
            )

        # Third-party double_block patch AND Veda attention override both ran unimpeded!
        self.assertEqual(spy_blocks, [1])
        self.assertGreater(len(veda_calls), 0)
        self.assertEqual(receipt2.block_calls, 2)
        self.assertEqual(receipt2.damped_blocks, {1, 2})
        self.assertLess(receipt2.last_in_subspace_error, 1e-5)
        self.assertLess(receipt2.last_perp_ratio, 1.0)

        # CRITICAL (#82): Generated frames (3:) MUST differ from clean baseline (not zeroed by _mod_gate!).
        gen_diff = float((v_damped[:, :, 3:] - v_clean[:, :, 3:]).abs().max().item())
        self.assertGreater(gen_diff, 1e-4)

        # Inside block 2, ALL non-generated rows (text, audio, and carried prefix :ctx_tok) after block 1==clean?
        # Wait: block 1 modified generated tokens, which attend into block 2; check isolated single-block hook!
        single_damped, single_rec = sps.apply_subspace_drift_damper(clean_base, rank=8, damping=0.65, blocks=(2,))
        obs_single_clean = clean_base.clone()
        obs_single_clean.set_model_patch_replace(make_observer("s_clean"), "dit", "double_block", 2)
        obs_single_damp = single_damped.clone()
        b2_patch = obs_single_damp.model_options["transformer_options"]["patches_replace"]["dit"][("double_block", 2)]
        obs_single_damp.set_model_patch_replace(make_observer("s_damp", b2_patch), "dit", "double_block", 2)

        with torch.no_grad():
            obs_single_clean.model.diffusion_model.forward(
                [video.clone(), audio.clone()], torch.tensor([600.0]), text,
                transformer_options=dict(obs_single_clean.model_options["transformer_options"]),
                denoise_mask=mask,
            )
            obs_single_damp.model.diffusion_model.forward(
                [video.clone(), audio.clone()], torch.tensor([600.0]), text,
                transformer_options=dict(obs_single_damp.model_options["transformer_options"]),
                denoise_mask=mask,
            )
        layout = PackedLayout(5, 6, 4, 6, 10)
        va, vb, _ = next(s for s in layout.segments if s[2] == "video")
        frame_tokens = (4 // 2) * (6 // 2)
        s_gen0 = va + 3 * frame_tokens
        # Bit-identical on text, audio, AND carried `:ctx_tok` prefix tokens; modified strictly on [s_gen0:vb]!
        self.assertTrue(torch.equal(captured_h["s_damp"][:s_gen0], captured_h["s_clean"][:s_gen0]))
        self.assertFalse(torch.equal(captured_h["s_damp"][s_gen0:vb], captured_h["s_clean"][s_gen0:vb]))
        self.assertEqual(single_rec.block_calls, 1)

    def test_ref_img_cut_mode_and_full_sampler_loop_with_step0_cache_and_zero_carry_err(self):
        base = make_tiny_patcher(num_layers=3, hidden_size=256)
        text = torch.randn(1, 5, 64)

        # 1. Cut-memory / Ref2VA mode (ctx_tok == 0, anchor comes strictly from ref_img block in PackedLayout!)
        ref_lat = torch.randn(1, 24, 2, 4, 6)
        payload = {
            "refs": [{"kind": "video", "latent": ref_lat, "latent_t": 2, "latent_h": 4, "latent_w": 6, "ref_audio_t": 0}],
            "cond_video_latents": [ref_lat],
        }
        patched_ref, rec_ref = sps.apply_subspace_drift_damper(base, rank=8, damping=0.55, blocks="1-2")
        video_cut = torch.randn(1, 24, 5, 4, 6)
        audio_cut = torch.randn(1, 32, 2, 8)
        with torch.no_grad():
            v_cut_base = base.model.diffusion_model.forward(
                [video_cut.clone(), audio_cut.clone()], torch.tensor([700.0]), text,
                minimax_payload=dict(payload),
            )[0]
            v_cut_damp = patched_ref.model.diffusion_model.forward(
                [video_cut.clone(), audio_cut.clone()], torch.tensor([700.0]), text,
                transformer_options=dict(patched_ref.model_options["transformer_options"]),
                minimax_payload=dict(payload),
            )[0]
        self.assertEqual(rec_ref.block_calls, 2)
        self.assertGreater(float((v_cut_damp - v_cut_base).abs().max().item()), 1e-4)

        # 2. Full multi-step SamplerCustomAdvanced run combining Mechanism 1 (Soft-Prefix) + Mechanism 2 (Subspace Damper)
        src = make_h3_av_latent(tokens=7, h=4, w=6, seed=51)
        tgt = make_h3_av_latent(tokens=12, h=4, w=6, seed=52)
        src_v, src_a = latents.split_h3_latent(src, "test")
        cont, carried_v, carried_a, _ = latents.build_continuation(tgt, src_v, src_a, 22, True)
        soft_lat, soft_cfg = sps.build_soft_prefix_latent(
            cont, carried_v, soft_prefix_sigma=0.05, tail_tokens=3, micro_reg_noise=0.03, seed=9
        )
        assert soft_cfg is not None

        patched_full, rec_full = sps.apply_subspace_drift_damper(
            base,
            rank=8,
            damping=0.50,
            blocks=(1, 2),
            carried_video=carried_v,
            carried_audio=carried_a,
        )

        cb_carry_errs: list[float] = []

        def check_cb(step, x0, x, total):
            # Inside preview callback, x0 is already restored in internal coordinates (scale_factor=1, audio_scale=3)
            cb_v, cb_a = x0.tensors
            err_v = float((cb_v[:, :, :7] - carried_v).abs().max().item())
            err_a = float((cb_a[..., : carried_a.shape[-1]] - carried_a * 3.0).abs().max().item())
            cb_carry_errs.append(max(err_v, err_a))

        guider = RealTinyGuider(patched_full, text)
        noise = types.SimpleNamespace(
            seed=7,
            generate_noise=lambda lat: NestedTensor([torch.randn_like(t) for t in lat["samples"].tensors]),
        )
        sigmas = torch.linspace(1.0, 0.0, 5)  # 4 sampling steps

        def prep_cb(model, steps, output):
            def _cap(i, x0, x, total):
                output["x0"] = x0
                check_cb(i, x0, x, total)
            return _cap

        with mock.patch("latent_preview.prepare_callback", side_effect=prep_cb):
            out_res = SamplerCustomAdvanced.execute(noise, guider, object(), sigmas, soft_lat)

        normal_lat, denoised_lat = out_res.args
        # Across 4 steps on 2 blocks: 8 block_calls, but Step-0 cache builds subspace ONLY once per block (2 total)!
        self.assertEqual(rec_full.block_calls, 8)
        self.assertEqual(rec_full.subspace_builds, 2)
        self.assertEqual(rec_full.restored_samples, 1)
        self.assertEqual(len(cb_carry_errs), 4)
        self.assertEqual(max(cb_carry_errs), 0.0)

        out_v, out_a = normal_lat["samples"].tensors
        self.assertEqual(latents.carried_difference(out_v, out_a, carried_v, carried_a), 0.0)
        den_v, _ = denoised_lat["samples"].tensors
        self.assertTrue(torch.equal(den_v[:, :, :7], carried_v))

    def test_20_hop_autoregressive_chain_bounds_orthogonal_drift(self):
        """Simulate a 20-hop autoregressive feature chain where each hop amplifies tail defects + injects
        out-of-subspace HF residual noise; verify Mechanism 1 + Mechanism 2 tightly bound drift with carryErr == 0.
        """
        torch.manual_seed(2026)
        d_dim, rank, hp, wp = 64, 8, 4, 4
        ft = hp * wp
        root_tokens = torch.randn(5 * ft, d_dim) * 0.6
        root_sub = sps.compute_anchor_subspace(root_tokens, rank=rank)
        assert root_sub is not None
        u_r = root_sub.basis
        # Clean signal lives strictly inside the scene's rank-8 subspace
        clean_scene = (root_tokens @ u_r) @ u_r.T

        unprotected_cur = clean_scene.clone()
        protected_cur = clean_scene.clone()

        for hop in range(20):
            gen = torch.Generator("cpu").manual_seed(500 + hop)
            step_noise = torch.randn((5 * ft, d_dim), generator=gen) * 0.18
            _, orth_noise = sps.project_subspace_residual(step_noise, root_sub)
            in_sub_motion = ((torch.randn((5 * ft, rank), generator=gen) * 0.05) @ u_r.T)

            # Each hop starts from baseline in-subspace state and receives a DiT block residual composed of:
            # prompt in-subspace motion + amplified carried orthogonal defect from hop-1 + fresh orthogonal HF noise.
            _, prev_unprot_orth = sps.project_subspace_residual(unprotected_cur, root_sub)
            unprot_base = (unprotected_cur @ u_r) @ u_r.T
            unprot_block_delta = in_sub_motion + 1.08 * prev_unprot_orth + orth_noise
            unprotected_cur = unprot_base + unprot_block_delta

            # Protected hop: soft-prefix tail ramp reduces HF error copying across the boundary, and
            # SubspaceDriftDamper damps the block residual's orthogonal component while keeping 100% of in_sub_motion.
            soft_sched = sps.soft_prefix_schedule(5, soft_prefix_sigma=0.06, tail_tokens=3)
            feedback_gain = (1.0 - 2.5 * soft_sched).view(5, 1, 1).expand(5, ft, 1).reshape(5 * ft, 1)
            _, prev_prot_orth = sps.project_subspace_residual(protected_cur, root_sub)
            prot_base = (protected_cur @ u_r) @ u_r.T
            prot_block_delta = in_sub_motion + (1.08 * feedback_gain) * prev_prot_orth + orth_noise
            damped_delta = sps.damp_orthogonal_residual(
                prot_block_delta, root_sub, damping=0.60, hp=hp, wp=wp, h_in_gen=prot_base
            )
            protected_cur = prot_base + damped_delta

        # 100% of cumulative in-subspace motion trajectory matches bit-for-bit up to FP32 tolerance!
        self.assertTrue(torch.allclose(protected_cur @ u_r, unprotected_cur @ u_r, atol=1e-4))
        _, final_unprot_perp = sps.project_subspace_residual(unprotected_cur, root_sub)
        _, final_prot_perp = sps.project_subspace_residual(protected_cur, root_sub)
        self.assertLess(float(final_prot_perp.norm().item()), float(final_unprot_perp.norm().item()) * 0.15)

    def test_bfloat16_autograd_and_standalone_mod_segments_with_ending_pin(self):
        """Verify bfloat16 `:ctx_tok` + `:end_tok` bit-identity, autograd out-of-place safety,
        standalone `mod_segments` span inference, and fresh-clip zero-anchor safe pass-through.
        """
        base = make_tiny_patcher(num_layers=3, hidden_size=256)

        # 1. Fresh T2VA clip (no prefix mask, no ref_img, no cond) safely passes through with 0 damped calls.
        patched_fresh, rec_fresh = sps.apply_subspace_drift_damper(base, rank=8, damping=0.55, blocks=(1, 2))
        v_fresh = torch.randn(1, 24, 5, 4, 6)
        a_fresh = torch.randn(1, 32, 2, 8)
        text = torch.randn(1, 5, 64)
        with torch.no_grad():
            out_fresh_base = base.model.diffusion_model.forward([v_fresh.clone(), a_fresh.clone()], torch.tensor([500.0]), text)[0]
            out_fresh_pat = patched_fresh.model.diffusion_model.forward(
                [v_fresh.clone(), a_fresh.clone()],
                torch.tensor([500.0]),
                text,
                transformer_options=dict(patched_fresh.model_options["transformer_options"]),
            )[0]
        self.assertEqual(rec_fresh.block_calls, 0)
        self.assertTrue(torch.equal(out_fresh_pat, out_fresh_base))

        # 2. Standalone SubspaceDriftDamper (no DIFFUSION_MODEL wrapper) infers prefix + ending spans from mod_segments
        standalone_patcher = base.clone()
        standalone_rec = sps.SubspaceDamperReceipt()
        standalone_patch = sps.SubspaceDriftDamper(2, rank=8, damping=0.60, receipt=standalone_rec)
        standalone_patcher.set_model_patch_replace(standalone_patch, "dit", "double_block", 2)

        mask_bridge = torch.ones(1, 1, 6, 4, 6)
        mask_bridge[:, :, :2] = 0.0   # 2 prefix tokens
        mask_bridge[:, :, -1:] = 0.0  # 1 ending token
        v6 = torch.randn(1, 24, 6, 4, 6)
        a6 = torch.randn(1, 32, 2, 10)
        with torch.no_grad():
            out_br_base = base.model.diffusion_model.forward(
                [v6.clone(), a6.clone()], torch.tensor([600.0]), text, denoise_mask=mask_bridge
            )[0]
            out_br_damp = standalone_patcher.model.diffusion_model.forward(
                [v6.clone(), a6.clone()],
                torch.tensor([600.0]),
                text,
                transformer_options=dict(standalone_patcher.model_options["transformer_options"]),
                denoise_mask=mask_bridge,
            )[0]
        self.assertEqual(standalone_rec.block_calls, 1)
        self.assertGreater(float((out_br_damp[:, :, 2:5] - out_br_base[:, :, 2:5]).abs().max().item()), 1e-4)

        # 3. Direct bfloat16 + requires_grad=True block invocation preserves prefix & ending bit-identically
        layout = PackedLayout(4, 5, 4, 6, 6)
        va, vb, _ = next(s for s in layout.segments if s[2] == "video")
        ft = (4 // 2) * (6 // 2)
        h_bf16 = torch.randn(layout.seq_len, 128, dtype=torch.bfloat16)
        h_orig_bf16 = h_bf16.clone()

        def inplace_bf16_block(args):
            # Simulates DiTBlock._mod_gate in-place mutation in bfloat16
            x = args["img"]
            x.add_(torch.sin(x) * 0.5)
            return {"img": x}

        bf16_rec = sps.SubspaceDamperReceipt()
        bf16_damper = sps.SubspaceDriftDamper(
            0, rank=6, damping=0.65, prefix_tokens=2, ending_tokens=1, receipt=bf16_rec, collect_diagnostics=True
        )
        res_bf16 = bf16_damper({"img": h_bf16.clone(), "layout": layout}, {"original_block": inplace_bf16_block})
        ref_bf16 = inplace_bf16_block({"img": h_orig_bf16.clone()})["img"]

        s_gen0 = va + 2 * ft
        s_gen1 = vb - 1 * ft
        self.assertTrue(torch.equal(res_bf16["img"][:s_gen0], ref_bf16[:s_gen0]))
        self.assertTrue(torch.equal(res_bf16["img"][s_gen1:], ref_bf16[s_gen1:]))
        self.assertFalse(torch.equal(res_bf16["img"][s_gen0:s_gen1], ref_bf16[s_gen0:s_gen1]))
        self.assertLess(bf16_rec.last_in_subspace_error, 1e-5)

        # Autograd-tracked input is returned out-of-place without in-place autograd error
        h_grad = torch.randn(layout.seq_len, 128, dtype=torch.float32, requires_grad=True)
        res_grad = bf16_damper(
            {"img": h_grad, "layout": layout},
            {"original_block": lambda a: {"img": a["img"] + 0.3 * torch.tanh(a["img"])}},
        )
        self.assertIsNot(res_grad["img"], h_grad)

    def test_soft_prefix_with_continuity_protection_wavelet_ot_subspace_damper_and_save_segment(self):
        """End-to-end: H3C_Continue(soft_prefix_sigma=0.05) -> H3C_ContinuityProtection(mode='wavelet_ot') -> H3C_SaveSegment."""
        from h3_continuity import protection

        patcher = make_tiny_patcher(num_layers=4, hidden_size=256)
        src = make_h3_av_latent(tokens=12, h=4, w=6, seed=41)
        tgt = make_h3_av_latent(tokens=17, h=4, w=6, seed=42)
        src_v, src_a = latents.split_h3_latent(src, "test")
        src_frames = timing.frames_for_tokens(int(src_v.shape[2]))
        src_w, src_h = latents.pixel_size(src_v)

        with tempfile.TemporaryDirectory() as tmpdir:
            folder = os.path.join(tmpdir, "soft_prot_seq")
            os.makedirs(folder, exist_ok=True)
            entry1 = {
                "index": 1,
                "stem": store.stem(1),
                "frames": src_frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": src_w,
                "latent_height": src_h,
                "video": None,
                "audio_sample_rate": None,
                "description": "root clip",
                "created": "2026-12-30T00:00:00",
            }
            store.save_segment(folder, entry1, src_v, src_a, None)
            store.write_manifest(folder, {"version": 1, "name": "soft_prot_seq", "segments": [entry1], "takes": []})

            seq = nodes.SequenceRef("soft_prot_seq", folder, 2, entry1, src_v, src_a)
            soft_lat, _, _, soft_plan, _, cont_model = nodes.H3C_Continue.execute(
                seq, tgt, "22", True, soft_prefix_sigma=0.05, soft_prefix_tail_tokens=3, model=patcher
            ).args
            self.assertIsNotNone(soft_plan.soft_prefix)
            self.assertIsNot(cont_model, patcher)

            # Negative check: non-zero mask inside clean leading prefix must still be rejected by prepare_latent
            bad_lat = dict(soft_lat)
            bad_vm = soft_lat["noise_mask"].tensors[0].clone()
            bad_vm[:, :, 0] = 0.01
            bad_lat["noise_mask"] = NestedTensor((bad_vm, soft_lat["noise_mask"].tensors[1].clone()))
            with self.assertRaisesRegex(ValueError, "mask"):
                protection.prepare_latent(bad_lat, soft_plan)

            # Downstream H3C_ContinuityProtection must cleanly replace H3C_Continue's OUTER_SAMPLE restorer
            # without double-failing receipt digests.
            prot_model, prot_lat, prot_seg, prot_info = protection.H3C_ContinuityProtection.execute(
                cont_model, soft_lat, soft_plan, enabled=True, strength=0.70, mode="wavelet_ot"
            ).args
            self.assertIn("mode wavelet_ot", prot_info)
            self.assertIn("Subspace drift damper active", prot_info)
            dit_patches = ((prot_model.model_options.get("transformer_options") or {}).get("patches_replace") or {}).get("dit") or {}
            self.assertTrue(any(getattr(p, "_h3c_subspace_damper", False) for p in dit_patches.values()))

            # Sample through real SamplerCustomAdvanced + model_function_wrapper + DIFFUSION_MODEL wrapper + post_cfg
            class _ProtectedTinyGuider(RealTinyGuider):
                def outer_sample(
                    self, noise, latent_image, sampler, sigmas, denoise_mask=None,
                    callback=None, disable_pbar=False, seed=None, latent_shapes=None,
                ):
                    import comfy.patcher_extension as pe

                    core = self.model_patcher.model
                    core.latent_shapes = latent_shapes
                    mask_conds = core._denoise_mask_values(denoise_mask, latent_shapes) if denoise_mask is not None else {}
                    v_mask = mask_conds.get("denoise_mask")
                    a_mask = mask_conds.get("audio_denoise_mask")

                    x_packed = core.process_latent_in(latent_image)
                    n_packed = core.process_latent_in(noise)
                    x = x_packed * (1.0 - denoise_mask) + n_packed * denoise_mask if denoise_mask is not None else n_packed.clone()

                    topts_base = self.model_options.get("transformer_options", {})
                    payload = dict(self.extra_payload, audio_scale=core.audio_scale())
                    unet_wrap = self.model_options.get("model_function_wrapper")
                    post_cfg_fns = list(self.model_options.get("sampler_post_cfg_function") or ())

                    def _raw_apply(inp, ts, **c):
                        v_cur, a_cur = comfy.utils.unpack_latents(inp, latent_shapes)
                        c_topts = c.get("transformer_options", {})
                        dm_wrappers = pe.get_all_wrappers(pe.WrappersMP.DIFFUSION_MODEL, self.model_options, is_model_options=True)
                        exec_dm = pe.WrapperExecutor.new_executor(
                            core.diffusion_model.forward, dm_wrappers
                        )
                        vel_v, vel_a = exec_dm.execute(
                            [v_cur, a_cur],
                            ts * 1000.0,
                            self.text_embeds,
                            c_topts,
                            minimax_payload=payload,
                            denoise_mask=v_mask,
                            audio_denoise_mask=a_mask,
                        )
                        vel_packed = comfy.utils.pack_latents((vel_v, vel_a))[0]
                        return inp - ts * vel_packed

                    for step_i in range(len(sigmas) - 1):
                        s_cur = float(sigmas[step_i].item())
                        s_next = float(sigmas[step_i + 1].item())
                        self.step_sigmas.append(s_cur)
                        ts_tensor = torch.tensor([s_cur], dtype=x.dtype)
                        topts = dict(topts_base, sample_sigmas=sigmas)
                        with torch.no_grad():
                            if unet_wrap is not None:
                                x0_est = unet_wrap(_raw_apply, {"input": x, "timestep": ts_tensor, "c": {"transformer_options": topts}})
                            else:
                                x0_est = _raw_apply(x, ts_tensor, transformer_options=topts)
                            for pfn in post_cfg_fns:
                                x0_est = pfn({"denoised": x0_est, "sigma": ts_tensor, "input": x, "model_options": self.model_options})
                        if denoise_mask is not None:
                            x0_est = x0_est * denoise_mask + x_packed * (1.0 - denoise_mask)
                        if callback is not None:
                            callback(step_i, x0_est, x, len(sigmas) - 1)
                        vel_packed = (x - x0_est) / max(s_cur, 1e-6)
                        dt = s_next - s_cur
                        x = x + dt * vel_packed
                        if denoise_mask is not None:
                            x = x * denoise_mask + x_packed * (1.0 - denoise_mask)
                    return core.process_latent_out(x)

            guider = _ProtectedTinyGuider(prot_model, torch.randn(1, 5, 64))
            sampler = comfy.samplers.ksampler("euler")
            sigmas = torch.tensor([1.0, 0.5, 0.0], dtype=torch.float32)

            class _Noise:
                def __init__(self, seed: int):
                    self.seed = seed

                def generate_noise(self, input_latent):
                    s = input_latent["samples"]
                    gen = torch.Generator("cpu").manual_seed(self.seed)
                    return NestedTensor(tuple(torch.randn(t.shape, generator=gen, dtype=t.dtype) for t in s.tensors))

            sampled_out = SamplerCustomAdvanced.execute(
                _Noise(77), guider, sampler, sigmas, prot_lat
            ).args[0]
            sampled_out[protection.RECEIPT_KEY] = prot_seg.protection_receipt

            # Verify exact carry preservation (carryErr == 0.0) and SubspaceDriftDamper execution
            out_v, out_a = latents.split_h3_latent(sampled_out, "test")
            c_tok = int(prot_seg.carried_video.shape[2])
            self.assertEqual(float((out_v[:, :, :c_tok] - prot_seg.carried_video).abs().max().item()), 0.0)
            self.assertTrue(prot_seg.protection_receipt.complete)
            desc = prot_seg.protection_receipt.descriptor
            self.assertAlmostEqual(desc.get("soft_prefix_sigma", 0.0), 0.05, places=6)
            self.assertGreater(desc.get("subspace_damper_calls", 0), 0)

            # Save through H3C_SaveSegment and confirm carryErr == 0.0 on disk and zero drift warnings
            with mock.patch.object(nodes, "sequences_root", return_value=tmpdir):
                save_info = nodes.H3C_SaveSegment.execute(
                    prot_seg, sampled_out, 24.0, False, 16
                ).args[0]
            self.assertNotIn("Warning: the carried frames changed", save_info)
            manifest = store.load_manifest(folder)
            entry2 = next(e for e in manifest["segments"] if e["index"] == 2)
            saved_v, saved_a = store.load_segment_latents(folder, entry2)
            self.assertEqual(float((saved_v[:, :, :c_tok] - prot_seg.carried_video).abs().max().item()), 0.0)
            c_start = prot_seg.carried_audio_start
            c_ticks = int(prot_seg.carried_audio.shape[-1])
            self.assertEqual(float((saved_a[..., c_start : c_start + c_ticks] - prot_seg.carried_audio).abs().max().item()), 0.0)
            self.assertEqual((entry2.get("timeline") or {}).get("degradation_protection", {}).get("soft_prefix_sigma"), 0.05)

    def test_multi_window_damping_pins_clean_prefix_subspace_across_steps(self):
        """Multi-window soft-prefix sampling: Window 1 builds & pins clean-prefix SVD basis;
        overlapping Window 2 and non-overlapping Window 3 damp all local generated tokens using
        that exact pinned basis across decreasing sigma steps without ever rebuilding from generated tokens.
        """
        torch.manual_seed(303)
        window_t, total_t = 8, 16
        lat_h, lat_w, d_dim = 4, 6, 128
        ft = (lat_h // 2) * (lat_w // 2)
        layout = PackedLayout(4, window_t, lat_h, lat_w, 6)
        va, vb, _ = next(s for s in layout.segments if s[2] == "video")

        def inplace_block(args):
            # Simulates DiTBlock._mod_gate in-place mutation producing strong orthogonal residuals.
            x = args["img"]
            x.add_(torch.sin(x * 1.7) * 0.45 + torch.cos(x * 0.9) * 0.25)
            return {"img": x}

        mask_state = sps._ForwardMaskState(active=True, run_epoch=1)
        receipt = sps.SubspaceDamperReceipt()
        damper = sps.SubspaceDriftDamper(
            24,
            rank=8,
            damping=0.60,
            prefix_tokens=6,
            clean_prefix_tokens=4,
            ending_tokens=0,
            total_tokens=total_t,
            collect_diagnostics=True,
            receipt=receipt,
            _mask_state=mask_state,
        )

        w1 = types.SimpleNamespace(index_list=list(range(0, 8)))    # clean 0..3, held soft 4..5, gen 6..7
        w2 = types.SimpleNamespace(index_list=list(range(4, 12)))   # held soft 0..1 (gp 4..5), gen 2..7 (gp 6..11)
        w3 = types.SimpleNamespace(index_list=list(range(8, 16)))   # all gen 0..7 (gp 8..15)

        pinned_basis_obj = None
        for step_idx, sigma in enumerate((1.0, 0.6, 0.2)):
            mask_state.sigma = sigma
            for w_idx, (cw, held_end_lp) in enumerate(((w1, 6), (w2, 2), (w3, 0))):
                gen = torch.Generator("cpu").manual_seed(1000 + step_idx * 10 + w_idx)
                h_in = torch.randn((layout.seq_len, d_dim), generator=gen, dtype=torch.float32)
                ref_out = inplace_block({"img": h_in.clone()})["img"]
                res = damper(
                    {"img": h_in.clone(), "layout": layout, "transformer_options": {"context_window": cw}},
                    {"original_block": inplace_block},
                )
                out = res["img"]

                if step_idx == 0 and w_idx == 0:
                    pinned_basis_obj = damper._cached_subspace
                    self.assertIsNotNone(pinned_basis_obj)
                    self.assertTrue(damper._cached_pinned)
                else:
                    # Exact same clean-prefix AnchorSubspace object reused across all later windows & steps!
                    self.assertIs(damper._cached_subspace, pinned_basis_obj)

                # All non-video tokens before `va` and after `vb` remain bit-identical.
                self.assertTrue(torch.equal(out[:va], ref_out[:va]))
                self.assertTrue(torch.equal(out[vb:], ref_out[vb:]))

                # Held prefix frames (clean + soft) remain bit-identical; every local generated frame is damped!
                gen_start = va + held_end_lp * ft
                if held_end_lp > 0:
                    self.assertTrue(torch.equal(out[va:gen_start], ref_out[va:gen_start]))
                for lp in range(held_end_lp, window_t):
                    f0 = va + lp * ft
                    f1 = f0 + ft
                    self.assertFalse(
                        torch.equal(out[f0:f1], ref_out[f0:f1]),
                        f"step {step_idx} window {w_idx + 1} local frame {lp} was not damped",
                    )

        self.assertEqual(receipt.block_calls, 9)
        self.assertEqual(receipt.subspace_builds, 1)
        self.assertEqual(receipt.damped_blocks, {24})
        self.assertLess(receipt.last_in_subspace_error, 1e-5)
        self.assertLess(receipt.last_perp_ratio, 1.0)

    def test_multi_window_ending_tokens_and_wrapped_non_contiguous_spans(self):
        """When ending_tokens > 0, Window 1 damps its trailing generated tokens and only the final
        window protects the global ending tokens; wrapped windows damp non-contiguous gen_ranges cleanly.
        """
        torch.manual_seed(404)
        window_t, total_t = 8, 16
        lat_h, lat_w, d_dim = 4, 6, 128
        ft = (lat_h // 2) * (lat_w // 2)
        layout = PackedLayout(4, window_t, lat_h, lat_w, 6)
        va, vb, _ = next(s for s in layout.segments if s[2] == "video")

        def inplace_block(args):
            x = args["img"]
            x.add_(torch.sin(x * 1.5) * 0.5)
            return {"img": x}

        mask_state = sps._ForwardMaskState(active=True, sigma=1.0, run_epoch=1)
        receipt = sps.SubspaceDamperReceipt()
        damper = sps.SubspaceDriftDamper(
            30,
            rank=8,
            damping=0.60,
            prefix_tokens=6,
            clean_prefix_tokens=4,
            ending_tokens=2,
            total_tokens=total_t,
            receipt=receipt,
            _mask_state=mask_state,
        )

        # Window 1 [0..7]: trailing local frames 6..7 are GENERATED (gp 6..7 < 14), NOT ending!
        w1 = types.SimpleNamespace(index_list=list(range(0, 8)))
        h1 = torch.randn(layout.seq_len, d_dim)
        ref1 = inplace_block({"img": h1.clone()})["img"]
        out1 = damper(
            {"img": h1.clone(), "layout": layout, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out1[: va + 6 * ft], ref1[: va + 6 * ft]))
        self.assertFalse(torch.equal(out1[va + 6 * ft : vb], ref1[va + 6 * ft : vb]))
        self.assertEqual(receipt.subspace_builds, 1)
        pinned_sub = damper._cached_subspace

        # Window 3 [8..15]: local 0..5 (gp 8..13) are generated; ONLY local 6..7 (gp 14..15) are protected ending!
        w3 = types.SimpleNamespace(index_list=list(range(8, 16)))
        h3 = torch.randn(layout.seq_len, d_dim)
        ref3 = inplace_block({"img": h3.clone()})["img"]
        out3 = damper(
            {"img": h3.clone(), "layout": layout, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out3[:va], ref3[:va]))
        for lp in range(0, 6):
            self.assertFalse(torch.equal(out3[va + lp * ft : va + (lp + 1) * ft], ref3[va + lp * ft : va + (lp + 1) * ft]))
        self.assertTrue(torch.equal(out3[va + 6 * ft : vb], ref3[va + 6 * ft : vb]))
        self.assertTrue(torch.equal(out3[vb:], ref3[vb:]))
        # Pinned clean-prefix basis was NOT overwritten by Window 3's ending tokens.
        self.assertIs(damper._cached_subspace, pinned_sub)
        self.assertEqual(receipt.subspace_builds, 1)

        # Wrapped window with non-contiguous generated spans: [10, 11, 0, 1, 2, 3, 4, 5, 6, 7]
        layout_wrap = PackedLayout(4, 10, lat_h, lat_w, 6)
        va_w, vb_w, _ = next(s for s in layout_wrap.segments if s[2] == "video")
        w_wrap = types.SimpleNamespace(index_list=[10, 11, 0, 1, 2, 3, 4, 5, 6, 7])
        rec_wrap = sps.SubspaceDamperReceipt()
        damper_wrap = sps.SubspaceDriftDamper(
            30,
            rank=8,
            damping=0.60,
            prefix_tokens=6,
            clean_prefix_tokens=4,
            ending_tokens=0,
            total_tokens=total_t,
            receipt=rec_wrap,
        )
        h_w = torch.randn(layout_wrap.seq_len, d_dim)
        ref_w = inplace_block({"img": h_w.clone()})["img"]
        out_w = damper_wrap(
            {"img": h_w.clone(), "layout": layout_wrap, "transformer_options": {"context_window": w_wrap}},
            {"original_block": inplace_block},
        )["img"]
        # Local 0..1 (gp 10..11) and 8..9 (gp 6..7) are damped; local 2..7 (gp 0..5) remain bit-identical!
        self.assertFalse(torch.equal(out_w[va_w : va_w + 2 * ft], ref_w[va_w : va_w + 2 * ft]))
        self.assertTrue(torch.equal(out_w[va_w + 2 * ft : va_w + 8 * ft], ref_w[va_w + 2 * ft : va_w + 8 * ft]))
        self.assertFalse(torch.equal(out_w[va_w + 8 * ft : vb_w], ref_w[va_w + 8 * ft : vb_w]))
        self.assertEqual(rec_wrap.subspace_builds, 1)

        # Autograd out-of-place safety on non-contiguous gen_ranges
        h_grad = torch.randn(layout_wrap.seq_len, d_dim, requires_grad=True)
        res_grad = damper_wrap(
            {"img": h_grad, "layout": layout_wrap, "transformer_options": {"context_window": w_wrap}},
            {"original_block": lambda a: {"img": a["img"] + 0.3 * torch.tanh(a["img"])}},
        )
        self.assertIsNot(res_grad["img"], h_grad)

    def test_multi_window_fallback_basis_upgrade_and_no_anchor_skip(self):
        """If a non-prefix window executes before Window 1:
        - With no anchors and no cached basis: skips damping without building from generated tokens.
        - With cond/ref_img anchors: builds temporary fallback basis and upgrades when Window 1 runs.
        """
        torch.manual_seed(505)
        window_t, total_t = 8, 16
        lat_h, lat_w, d_dim = 4, 6, 128
        ft = (lat_h // 2) * (lat_w // 2)

        def inplace_block(args):
            x = args["img"]
            x.add_(torch.sin(x * 1.4) * 0.4)
            return {"img": x}

        # 1. No cond/ref_img: Window 3 before Window 1 skips damping cleanly
        layout_plain = PackedLayout(4, window_t, lat_h, lat_w, 6)
        mask_state = sps._ForwardMaskState(active=True, sigma=1.0, run_epoch=1)
        rec1 = sps.SubspaceDamperReceipt()
        damper1 = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=6, clean_prefix_tokens=4,
            total_tokens=total_t, receipt=rec1, _mask_state=mask_state,
        )
        w3 = types.SimpleNamespace(index_list=list(range(8, 16)))
        h3 = torch.randn(layout_plain.seq_len, d_dim)
        ref3 = inplace_block({"img": h3.clone()})["img"]
        out3 = damper1(
            {"img": h3.clone(), "layout": layout_plain, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out3, ref3))
        self.assertEqual(rec1.block_calls, 0)
        self.assertEqual(rec1.subspace_builds, 0)
        self.assertIsNone(damper1._cached_subspace)

        # 2. Layout with ref_img: Window 2 builds temporary fallback, Window 1 upgrades & pins, Window 3 reuses pinned
        va_ref = 4 + 2 * ft  # text(4) + ref_img(2*ft)
        vb_ref = va_ref + window_t * ft
        seq_len_ref = vb_ref + 6
        layout_with_ref = types.SimpleNamespace(
            signature=(1, window_t, lat_h, lat_w),
            segments=[
                (0, 4, "text"),
                (4, va_ref, "ref_img"),
                (va_ref, vb_ref, "video"),
                (vb_ref, seq_len_ref, "audio"),
            ],
        )
        rec2 = sps.SubspaceDamperReceipt()
        damper2 = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=6, clean_prefix_tokens=4,
            total_tokens=total_t, receipt=rec2, _mask_state=mask_state,
        )
        w2 = types.SimpleNamespace(index_list=list(range(4, 12)))
        w1 = types.SimpleNamespace(index_list=list(range(0, 8)))

        h_w2 = torch.randn(seq_len_ref, d_dim)
        ref_w2 = inplace_block({"img": h_w2.clone()})["img"]
        out_w2 = damper2(
            {"img": h_w2.clone(), "layout": layout_with_ref, "transformer_options": {"context_window": w2}},
            {"original_block": inplace_block},
        )["img"]
        self.assertFalse(torch.equal(out_w2[va_ref + 2 * ft : vb_ref], ref_w2[va_ref + 2 * ft : vb_ref]))
        self.assertTrue(torch.equal(out_w2[: va_ref + 2 * ft], ref_w2[: va_ref + 2 * ft]))
        self.assertEqual(rec2.subspace_builds, 1)
        self.assertFalse(damper2._cached_pinned)
        fallback_sub = damper2._cached_subspace

        # Now Window 1 runs: upgrades fallback to pinned clean-prefix basis!
        h_w1 = torch.randn(seq_len_ref, d_dim)
        damper2(
            {"img": h_w1.clone(), "layout": layout_with_ref, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )
        self.assertEqual(rec2.subspace_builds, 2)
        self.assertTrue(damper2._cached_pinned)
        pinned_sub = damper2._cached_subspace
        self.assertIsNot(pinned_sub, fallback_sub)

        # Now Window 3 runs: reuses upgraded pinned clean-prefix basis without rebuilding!
        h_w3 = torch.randn(seq_len_ref, d_dim)
        damper2(
            {"img": h_w3.clone(), "layout": layout_with_ref, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )
        self.assertEqual(rec2.subspace_builds, 2)
        self.assertIs(damper2._cached_subspace, pinned_sub)

    def test_multi_window_malformed_context_window_and_causal_anchor_skip_safely(self):
        """Malformed context_window objects, causal_anchor_index windows, and missing total_tokens
        when ending_tokens > 0 skip damping cleanly without errors or token mutation.
        """
        torch.manual_seed(606)
        window_t, lat_h, lat_w, d_dim = 8, 4, 6, 128
        layout = PackedLayout(4, window_t, lat_h, lat_w, 6)

        def inplace_block(args):
            x = args["img"]
            x.add_(torch.sin(x) * 0.5)
            return {"img": x}

        rec = sps.SubspaceDamperReceipt()
        damper = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=4, clean_prefix_tokens=3,
            ending_tokens=0, total_tokens=16, receipt=rec,
        )

        bad_windows = (
            object(),
            types.SimpleNamespace(index_list=None),
            types.SimpleNamespace(index_list=[0, 1]),
            types.SimpleNamespace(index_list=["x"] * window_t),
            types.SimpleNamespace(index_list=[True] + list(range(1, window_t))),
            types.SimpleNamespace(index_list=[-1] + list(range(1, window_t))),
            types.SimpleNamespace(index_list=list(range(window_t)), causal_anchor_index=0),
        )
        for bad_cw in bad_windows:
            h_in = torch.randn(layout.seq_len, d_dim)
            ref = inplace_block({"img": h_in.clone()})["img"]
            out = damper(
                {"img": h_in.clone(), "layout": layout, "transformer_options": {"context_window": bad_cw}},
                {"original_block": inplace_block},
            )["img"]
            self.assertTrue(torch.equal(out, ref))
        self.assertEqual(rec.block_calls, 0)
        self.assertEqual(rec.subspace_builds, 0)

        # Ending tokens > 0 without total_tokens in windowed mode also skips safely (fail-closed).
        rec_no_total = sps.SubspaceDamperReceipt()
        damper_no_total = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=4, clean_prefix_tokens=3,
            ending_tokens=2, total_tokens=None, receipt=rec_no_total,
        )
        h_nt = torch.randn(layout.seq_len, d_dim)
        ref_nt = inplace_block({"img": h_nt.clone()})["img"]
        out_nt = damper_no_total(
            {"img": h_nt.clone(), "layout": layout, "transformer_options": {"context_window": types.SimpleNamespace(index_list=list(range(window_t)))}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out_nt, ref_nt))
        self.assertEqual(rec_no_total.block_calls, 0)

    def test_multi_window_outer_sample_fallback_total_tokens_and_protection_wiring(self):
        """Verify `_outer_sample_wrapper` captures `total_tokens` from `latent_shapes` for standalone
        callers, and `protection.patch_model` passes `total_tokens` into `apply_subspace_drift_damper`.
        """
        import comfy.patcher_extension as pe
        from h3_continuity import protection

        base = make_tiny_patcher(num_layers=3, hidden_size=256)
        text = torch.randn(1, 5, 64)

        # Standalone apply_subspace_drift_damper without explicit total_tokens:
        # _outer_sample_wrapper populates mask_state.total_tokens from latent_shapes!
        patched, rec = sps.apply_subspace_drift_damper(
            base,
            rank=8,
            damping=0.55,
            blocks=(2,),
            prefix_tokens=4,
            clean_prefix_tokens=3,
            ending_tokens=2,
        )
        damper_b2 = patched.model_options["transformer_options"]["patches_replace"]["dit"][("double_block", 2)]
        self.assertIsNone(damper_b2.total_tokens)

        v_full = torch.randn(1, 24, 10, 4, 6)
        a_full = torch.randn(1, 32, 2, 16)
        full_shapes = [v_full.shape, a_full.shape]

        dm_wrappers = pe.get_all_wrappers(pe.WrappersMP.DIFFUSION_MODEL, patched.model_options, is_model_options=True)
        outer_wrappers = pe.get_all_wrappers(pe.WrappersMP.OUTER_SAMPLE, patched.model_options, is_model_options=True)
        topts_base = dict(patched.model_options["transformer_options"])

        w1 = types.SimpleNamespace(index_list=[0, 1, 2, 3, 4, 5])  # clean 0..2, soft 3, gen 4..5
        w2 = types.SimpleNamespace(index_list=[4, 5, 6, 7, 8, 9])  # gen 0..3 (gp 4..7), ending 4..5 (gp 8..9)

        def _fake_outer_executor(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                                 disable_pbar=False, seed=None, latent_shapes=None):
            exec_dm = pe.WrapperExecutor.new_executor(patched.model.diffusion_model.forward, dm_wrappers)
            for s_val in (1.0, 0.5):
                ts = torch.tensor([s_val * 1000.0])
                for cw in (w1, w2):
                    v_win = v_full[:, :, cw.index_list].clone()
                    a_win = a_full[:, :, :, :10].clone()
                    with torch.no_grad():
                        exec_dm.execute(
                            [v_win, a_win], ts, text, dict(topts_base, context_window=cw),
                        )
            return latent_image

        exec_outer = pe.WrapperExecutor.new_executor(_fake_outer_executor, outer_wrappers)
        exec_outer.execute(None, NestedTensor((v_full, a_full)), None, torch.tensor([1.0, 0.5, 0.0]),
                           latent_shapes=full_shapes)

        # 2 steps x 2 windows = 4 block_calls, 1 subspace build (pinned on Window 1), total_tokens restored after run!
        self.assertEqual(rec.block_calls, 4)
        self.assertEqual(rec.subspace_builds, 1)
        self.assertIsNone(damper_b2._mask_state.total_tokens)

        # Verify protection.patch_model passes total_tokens into installed SubspaceDriftDamper patches.
        src = make_h3_av_latent(tokens=12, h=4, w=6, seed=61)
        tgt = make_h3_av_latent(tokens=17, h=4, w=6, seed=62)
        src_v, src_a = latents.split_h3_latent(src, "test")
        src_frames = timing.frames_for_tokens(int(src_v.shape[2]))
        src_w, src_h = latents.pixel_size(src_v)
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = os.path.join(tmpdir, "cw_prot_seq")
            os.makedirs(folder, exist_ok=True)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": src_frames, "context_frames": 0,
                "carried_audio": False, "latent_width": src_w, "latent_height": src_h,
                "video": None, "audio_sample_rate": None, "description": "root", "created": "2026-12-30T00:00:00",
            }
            store.save_segment(folder, entry1, src_v, src_a, None)
            store.write_manifest(folder, {"version": 1, "name": "cw_prot_seq", "segments": [entry1], "takes": []})
            seq = nodes.SequenceRef("cw_prot_seq", folder, 2, entry1, src_v, src_a)
            soft_lat, _, _, soft_plan, _, _ = nodes.H3C_Continue.execute(
                seq, tgt, "22", True, soft_prefix_sigma=0.05, soft_prefix_tail_tokens=3
            ).args
            prot_model, _, _, _ = protection.H3C_ContinuityProtection.execute(
                make_tiny_patcher(num_layers=4, hidden_size=256), soft_lat, soft_plan, enabled=True, strength=0.70,
            ).args
            dit_patches = ((prot_model.model_options.get("transformer_options") or {}).get("patches_replace") or {}).get("dit") or {}
            dampers = [p for p in dit_patches.values() if getattr(p, "_h3c_subspace_damper", False)]
            self.assertGreater(len(dampers), 0)
            expected_total = int(soft_lat["samples"].tensors[0].shape[2])
            for d in dampers:
                self.assertEqual(d.total_tokens, expected_total)

    def test_multi_window_prefix_tokens_none_unwrapped_and_wrapped_fail_closed(self):
        """When prefix_tokens is None in windowed mode:
        - Contiguous ascending windows classify clean prefix / held soft prefix / ending / gen from mask state.
        - Wrapped or non-contiguous index_list fails closed without mutating held prefix frames.
        """
        torch.manual_seed(707)
        window_t, total_t = 8, 16
        lat_h, lat_w, d_dim = 4, 6, 128
        ft = (lat_h // 2) * (lat_w // 2)
        layout = PackedLayout(4, window_t, lat_h, lat_w, 6)
        va, vb, _ = next(s for s in layout.segments if s[2] == "video")

        def inplace_block(args):
            x = args["img"]
            x.add_(torch.sin(x * 1.6) * 0.45)
            return {"img": x}

        mask_state = sps._ForwardMaskState(active=True, sigma=1.0, run_epoch=1, total_tokens=total_t)
        rec = sps.SubspaceDamperReceipt()
        damper = sps.SubspaceDriftDamper(
            24,
            rank=8,
            damping=0.60,
            prefix_tokens=None,
            clean_prefix_tokens=None,
            ending_tokens=0,
            total_tokens=total_t,
            receipt=rec,
            _mask_state=mask_state,
        )

        # Unwrapped Window 1 [0..7]: clean 0..3, held soft 4..5, gen 6..7
        mask_state.ctx_tok, mask_state.clean_ctx_tok, mask_state.end_tok = 6, 4, 0
        w1 = types.SimpleNamespace(index_list=list(range(0, 8)))
        h1 = torch.randn(layout.seq_len, d_dim)
        ref1 = inplace_block({"img": h1.clone()})["img"]
        out1 = damper(
            {"img": h1.clone(), "layout": layout, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out1[: va + 6 * ft], ref1[: va + 6 * ft]))
        self.assertFalse(torch.equal(out1[va + 6 * ft : vb], ref1[va + 6 * ft : vb]))
        self.assertEqual(rec.subspace_builds, 1)
        self.assertTrue(damper._cached_pinned)
        pinned_sub = damper._cached_subspace

        # Unwrapped Window 2 [4..11]: held soft 0..1 (clean=0), gen 2..7 -> reuses pinned basis
        mask_state.ctx_tok, mask_state.clean_ctx_tok, mask_state.end_tok = 2, 0, 0
        w2 = types.SimpleNamespace(index_list=list(range(4, 12)))
        h2 = torch.randn(layout.seq_len, d_dim)
        ref2 = inplace_block({"img": h2.clone()})["img"]
        out2 = damper(
            {"img": h2.clone(), "layout": layout, "transformer_options": {"context_window": w2}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out2[: va + 2 * ft], ref2[: va + 2 * ft]))
        self.assertFalse(torch.equal(out2[va + 2 * ft : vb], ref2[va + 2 * ft : vb]))
        self.assertIs(damper._cached_subspace, pinned_sub)
        self.assertEqual(rec.subspace_builds, 1)

        # Unwrapped Window 3 [8..15]: gen 0..5, ending 6..7 -> reuses pinned basis, protects ending
        mask_state.ctx_tok, mask_state.clean_ctx_tok, mask_state.end_tok = 0, 0, 2
        w3 = types.SimpleNamespace(index_list=list(range(8, 16)))
        h3 = torch.randn(layout.seq_len, d_dim)
        ref3 = inplace_block({"img": h3.clone()})["img"]
        out3 = damper(
            {"img": h3.clone(), "layout": layout, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )["img"]
        self.assertFalse(torch.equal(out3[va : va + 6 * ft], ref3[va : va + 6 * ft]))
        self.assertTrue(torch.equal(out3[va + 6 * ft : vb], ref3[va + 6 * ft : vb]))
        self.assertIs(damper._cached_subspace, pinned_sub)
        self.assertEqual(rec.block_calls, 3)

        # Wrapped window [10, 11, 0, 1, 2, 3, 4, 5, 6, 7] with prefix_tokens=None MUST fail closed!
        layout_wrap = PackedLayout(4, 10, lat_h, lat_w, 6)
        w_wrap = types.SimpleNamespace(index_list=[10, 11, 0, 1, 2, 3, 4, 5, 6, 7])
        rec_wrap = sps.SubspaceDamperReceipt()
        damper_wrap = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=None, total_tokens=total_t,
            receipt=rec_wrap, _mask_state=mask_state,
        )
        h_w = torch.randn(layout_wrap.seq_len, d_dim)
        ref_w = inplace_block({"img": h_w.clone()})["img"]
        out_w = damper_wrap(
            {"img": h_w.clone(), "layout": layout_wrap, "transformer_options": {"context_window": w_wrap}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out_w, ref_w))
        self.assertEqual(rec_wrap.block_calls, 0)
        self.assertEqual(rec_wrap.subspace_builds, 0)

        # Non-contiguous strided window [0, 2, 4, 6, 8, 10, 12, 14] with prefix_tokens=None also fails closed.
        w_stride = types.SimpleNamespace(index_list=[0, 2, 4, 6, 8, 10, 12, 14])
        h_s = torch.randn(layout.seq_len, d_dim)
        ref_s = inplace_block({"img": h_s.clone()})["img"]
        out_s = damper_wrap(
            {"img": h_s.clone(), "layout": layout, "transformer_options": {"context_window": w_stride}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out_s, ref_s))
        self.assertEqual(rec_wrap.block_calls, 0)

    def test_multi_window_epoch_increment_sigma_reset_and_cache_across_steps_false(self):
        """Verify run_epoch increment, sigma_reset, and cache_across_steps=False behavior in windowed mode."""
        torch.manual_seed(808)
        window_t, total_t = 8, 16
        lat_h, lat_w, d_dim = 4, 6, 128
        ft = (lat_h // 2) * (lat_w // 2)
        layout = PackedLayout(4, window_t, lat_h, lat_w, 6)
        va, vb, _ = next(s for s in layout.segments if s[2] == "video")

        def inplace_block(args):
            x = args["img"]
            x.add_(torch.sin(x * 1.5) * 0.45)
            return {"img": x}

        w1 = types.SimpleNamespace(index_list=list(range(0, 8)))
        w3 = types.SimpleNamespace(index_list=list(range(8, 16)))

        # 1. run_epoch increment invalidates cache: Window 3 (no anchors) skips, Window 1 rebuilds.
        mask_state = sps._ForwardMaskState(active=True, sigma=1.0, run_epoch=1)
        rec = sps.SubspaceDamperReceipt()
        damper = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=6, clean_prefix_tokens=4,
            total_tokens=total_t, receipt=rec, _mask_state=mask_state,
        )
        damper(
            {"img": torch.randn(layout.seq_len, d_dim), "layout": layout, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )
        epoch1_sub = damper._cached_subspace
        self.assertIsNotNone(epoch1_sub)
        self.assertEqual(rec.subspace_builds, 1)

        mask_state.run_epoch = 2
        mask_state.sigma = 0.8
        h_w3 = torch.randn(layout.seq_len, d_dim)
        ref_w3 = inplace_block({"img": h_w3.clone()})["img"]
        out_w3 = damper(
            {"img": h_w3.clone(), "layout": layout, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out_w3, ref_w3))
        self.assertEqual(rec.block_calls, 1)

        damper(
            {"img": torch.randn(layout.seq_len, d_dim), "layout": layout, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )
        self.assertEqual(rec.subspace_builds, 2)
        self.assertIsNot(damper._cached_subspace, epoch1_sub)
        epoch2_sub = damper._cached_subspace

        # 2. sigma_reset (increasing sigma within same epoch) clears cache: Window 3 skips, Window 1 rebuilds.
        mask_state.sigma = 0.5
        damper(
            {"img": torch.randn(layout.seq_len, d_dim), "layout": layout, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )
        self.assertIs(damper._cached_subspace, epoch2_sub)
        self.assertEqual(rec.block_calls, 3)

        mask_state.sigma = 0.9  # sigma_reset!
        h_w3_reset = torch.randn(layout.seq_len, d_dim)
        ref_w3_reset = inplace_block({"img": h_w3_reset.clone()})["img"]
        out_w3_reset = damper(
            {"img": h_w3_reset.clone(), "layout": layout, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out_w3_reset, ref_w3_reset))
        self.assertIsNone(damper._cached_subspace)
        self.assertEqual(rec.block_calls, 3)

        damper(
            {"img": torch.randn(layout.seq_len, d_dim), "layout": layout, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )
        self.assertEqual(rec.subspace_builds, 3)
        self.assertIsNot(damper._cached_subspace, epoch2_sub)

        # 3. cache_across_steps=False: Window 1 rebuilds at each decreasing sigma step while Window 3 reuses it.
        mask_nocache = sps._ForwardMaskState(active=True, sigma=1.0, run_epoch=1)
        rec_nc = sps.SubspaceDamperReceipt()
        damper_nc = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=6, clean_prefix_tokens=4,
            total_tokens=total_t, cache_across_steps=False, receipt=rec_nc, _mask_state=mask_nocache,
        )
        damper_nc(
            {"img": torch.randn(layout.seq_len, d_dim), "layout": layout, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )
        step1_sub = damper_nc._cached_subspace
        self.assertEqual(rec_nc.subspace_builds, 1)

        # Window 3 at same step reuses step1_sub without rebuilding.
        damper_nc(
            {"img": torch.randn(layout.seq_len, d_dim), "layout": layout, "transformer_options": {"context_window": w3}},
            {"original_block": inplace_block},
        )
        self.assertIs(damper_nc._cached_subspace, step1_sub)
        self.assertEqual(rec_nc.subspace_builds, 1)

        # Next step (decreasing sigma): Window 1 rebuilds because cache_across_steps=False!
        mask_nocache.sigma = 0.5
        damper_nc(
            {"img": torch.randn(layout.seq_len, d_dim), "layout": layout, "transformer_options": {"context_window": w1}},
            {"original_block": inplace_block},
        )
        self.assertEqual(rec_nc.subspace_builds, 2)
        self.assertIsNot(damper_nc._cached_subspace, step1_sub)
        self.assertEqual(rec_nc.block_calls, 3)

    def test_multi_window_total_tokens_validation_bounds_and_plain_5d_outer_fallback(self):
        """Verify total_tokens < 1 / bool / non-int rejection, gp >= total_tokens fail-closed behavior,
        and plain 5D video tensor support in _outer_sample_wrapper.
        """
        import comfy.patcher_extension as pe

        torch.manual_seed(909)
        base = make_tiny_patcher(num_layers=2, hidden_size=256)
        for bad_total in (-5, -1, 0, True, False, 1.5, "8"):
            with self.assertRaises(ValueError):
                sps.SubspaceDriftDamper(24, total_tokens=bad_total)
            with self.assertRaises(ValueError):
                sps.apply_subspace_drift_damper(base, total_tokens=bad_total)

        window_t, lat_h, lat_w, d_dim = 8, 4, 6, 128
        layout = PackedLayout(4, window_t, lat_h, lat_w, 6)

        def inplace_block(args):
            x = args["img"]
            x.add_(torch.sin(x * 1.4) * 0.5)
            return {"img": x}

        # gp >= total_tokens must fail closed (both with explicit prefix_tokens and prefix_tokens=None).
        oob_cw = types.SimpleNamespace(index_list=[6, 7, 8, 9, 10, 11, 12, 13])
        for prefix_tok, end_tok in ((4, 0), (4, 2), (None, 0)):
            rec_oob = sps.SubspaceDamperReceipt()
            damper_oob = sps.SubspaceDriftDamper(
                24, rank=8, damping=0.60, prefix_tokens=prefix_tok, ending_tokens=end_tok,
                total_tokens=12, receipt=rec_oob,
            )
            h_in = torch.randn(layout.seq_len, d_dim)
            ref = inplace_block({"img": h_in.clone()})["img"]
            out = damper_oob(
                {"img": h_in.clone(), "layout": layout, "transformer_options": {"context_window": oob_cw}},
                {"original_block": inplace_block},
            )["img"]
            self.assertTrue(torch.equal(out, ref))
            self.assertEqual(rec_oob.block_calls, 0)
            self.assertEqual(rec_oob.subspace_builds, 0)

        # Degenerate _mask_state.total_tokens <= 0 also fails closed.
        rec_zero = sps.SubspaceDamperReceipt()
        damper_zero = sps.SubspaceDriftDamper(
            24, rank=8, damping=0.60, prefix_tokens=4, total_tokens=None, receipt=rec_zero,
            _mask_state=sps._ForwardMaskState(active=True, total_tokens=0),
        )
        h_z = torch.randn(layout.seq_len, d_dim)
        ref_z = inplace_block({"img": h_z.clone()})["img"]
        out_z = damper_zero(
            {"img": h_z.clone(), "layout": layout, "transformer_options": {"context_window": types.SimpleNamespace(index_list=list(range(window_t)))}},
            {"original_block": inplace_block},
        )["img"]
        self.assertTrue(torch.equal(out_z, ref_z))
        self.assertEqual(rec_zero.block_calls, 0)

        # Plain 5D video tensor passed to _outer_sample_wrapper populates mask_state.total_tokens.
        patched, _ = sps.apply_subspace_drift_damper(
            base, rank=8, damping=0.55, blocks=(1,), prefix_tokens=4, ending_tokens=2,
        )
        damper_b1 = patched.model_options["transformer_options"]["patches_replace"]["dit"][("double_block", 1)]
        outer_wrappers = pe.get_all_wrappers(pe.WrappersMP.OUTER_SAMPLE, patched.model_options, is_model_options=True)
        seen_total: list[int | None] = []

        def _fake_outer_5d(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                           disable_pbar=False, seed=None, latent_shapes=None):
            seen_total.append(damper_b1._mask_state.total_tokens)
            return latent_image

        exec_outer = pe.WrapperExecutor.new_executor(_fake_outer_5d, outer_wrappers)
        plain_5d = torch.randn(1, 24, 14, 4, 6)
        exec_outer.execute(None, plain_5d, None, torch.tensor([1.0, 0.0]), latent_shapes=None)
        self.assertEqual(seen_total, [14])
        self.assertIsNone(damper_b1._mask_state.total_tokens)

    def test_unprotected_soft_prefix_with_continue_model_restores_at_sampler_exit(self):
        """Unprotected soft-prefix run with model wired through H3C_Continue yields drift == 0.0 before VAEDecode."""
        patcher = make_tiny_patcher(num_layers=3, hidden_size=256)
        src = make_h3_av_latent(tokens=12, h=4, w=6, seed=51)
        tgt = make_h3_av_latent(tokens=17, h=4, w=6, seed=52)
        src_v, src_a = latents.split_h3_latent(src, "test")

        with tempfile.TemporaryDirectory() as tmpdir:
            folder = os.path.join(tmpdir, "unprot_soft_seq")
            os.makedirs(folder, exist_ok=True)
            seq = nodes.SequenceRef("unprot_soft_seq", folder, 2, {"index": 1, "created": "2026-12-30T00:00:00"}, src_v, src_a)

            # soft_prefix_sigma == 0.0 passes model through untouched with zero wrapper overhead.
            _, _, _, zero_plan, _, zero_model = nodes.H3C_Continue.execute(
                seq, tgt, "22", True, soft_prefix_sigma=0.0, model=patcher
            ).args
            self.assertIsNone(zero_plan.soft_prefix)
            self.assertIs(zero_model, patcher)

            # soft_prefix_sigma > 0.0 with model connected attaches lightweight OUTER_SAMPLE restorer.
            soft_lat, _, _, soft_plan, soft_info, restorer_model = nodes.H3C_Continue.execute(
                seq, tgt, "22", True, soft_prefix_sigma=0.06, soft_prefix_tail_tokens=3, model=patcher
            ).args
            self.assertIsNotNone(soft_plan.soft_prefix)
            self.assertIsNot(restorer_model, patcher)
            self.assertIn("Sampler-exit prefix restoration attached.", soft_info)
            dit_patches = ((restorer_model.model_options.get("transformer_options") or {}).get("patches_replace") or {}).get("dit") or {}
            self.assertEqual(len(dit_patches), 0)

            guider = RealTinyGuider(restorer_model, torch.randn(1, 5, 64))
            sampler = comfy.samplers.ksampler("euler")
            sigmas = torch.tensor([1.0, 0.5, 0.0], dtype=torch.float32)

            class _Noise:
                def __init__(self, seed: int):
                    self.seed = seed

                def generate_noise(self, input_latent):
                    s = input_latent["samples"]
                    gen = torch.Generator("cpu").manual_seed(self.seed)
                    return NestedTensor(tuple(torch.randn(t.shape, generator=gen, dtype=t.dtype) for t in s.tensors))

            sampled_out = SamplerCustomAdvanced.execute(
                _Noise(91), guider, sampler, sigmas, soft_lat
            ).args[0]
            out_v, out_a = latents.split_h3_latent(sampled_out, "test")
            drift = latents.carried_difference(
                out_v, out_a, soft_plan.carried_video, soft_plan.carried_audio,
                audio_start=soft_plan.carried_audio_start,
            )
            self.assertEqual(drift, 0.0)

            with mock.patch("h3_continuity.timeline_api.service.authorize_sequence"):
                save_info = nodes.H3C_SaveSegment.execute(
                    soft_plan, sampled_out, 24.0, False, 16, images=None, audio=None
                ).args[0]
            self.assertNotIn("Warning:", save_info)

    def test_pause_malloc_graph_guards_svd_and_device_transfers_with_nullcontext_fallback(self):
        from contextlib import ExitStack, contextmanager, nullcontext
        import sys

        @contextmanager
        def _patch_model_prefetch(fake_mod):
            with ExitStack() as stack:
                comfy_pkg = sys.modules.get("comfy")
                if comfy_pkg is not None:
                    stack.enter_context(mock.patch.dict(sys.modules, {"comfy.model_prefetch": fake_mod}))
                    if fake_mod is None:
                        if hasattr(comfy_pkg, "model_prefetch"):
                            stack.enter_context(mock.patch.object(comfy_pkg, "model_prefetch", None))
                    else:
                        stack.enter_context(mock.patch.object(comfy_pkg, "model_prefetch", fake_mod, create=True))
                elif fake_mod is None:
                    stack.enter_context(mock.patch.dict(sys.modules, {"comfy.model_prefetch": None}))
                else:
                    fake_comfy = types.SimpleNamespace(model_prefetch=fake_mod)
                    stack.enter_context(
                        mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_prefetch": fake_mod})
                    )
                yield

        layout = PackedLayout(4, 5, 4, 6, 6)
        h_in = torch.randn(layout.seq_len, 64, dtype=torch.float32)

        events: list[str] = []

        def simple_block(args):
            self.assertNotEqual(events[-1:], ["enter"], "inner original_block must not run inside pause_malloc_graph")
            events.append("inner")
            x = args["img"]
            return {"img": x + 0.25 * torch.sin(x)}

        class _PauseSpy:
            def __enter__(self):
                events.append("enter")
                return self

            def __exit__(self, exc_type, exc, tb):
                events.append("exit")
                return False

        fake_prefetch = types.SimpleNamespace(pause_malloc_graph=lambda *a, **k: _PauseSpy())
        real_compute = sps.compute_anchor_subspace
        real_probe = sps._anchor_probe
        real_damp = sps.damp_orthogonal_residual

        def wrapped_probe(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "_anchor_probe must run inside pause_malloc_graph")
            events.append("probe")
            return real_probe(*args, **kwargs)

        def wrapped_compute(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "compute_anchor_subspace must run inside pause_malloc_graph")
            events.append("svd")
            return real_compute(*args, **kwargs)

        def wrapped_damp(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "damp_orthogonal_residual must run inside pause_malloc_graph")
            events.append("damp")
            return real_damp(*args, **kwargs)

        damper = sps.SubspaceDriftDamper(0, rank=6, damping=0.5, prefix_tokens=2)
        with _patch_model_prefetch(fake_prefetch):
            with mock.patch.object(sps, "_anchor_probe", side_effect=wrapped_probe), \
                    mock.patch.object(sps, "compute_anchor_subspace", side_effect=wrapped_compute), \
                    mock.patch.object(sps, "damp_orthogonal_residual", side_effect=wrapped_damp):
                damper({"img": h_in.clone(), "layout": layout}, {"original_block": simple_block})
        self.assertEqual(events, ["enter", "probe", "exit", "inner", "enter", "svd", "exit", "enter", "damp", "exit"])

        # Cross-device AnchorSubspace transfer must also execute inside pause_malloc_graph()
        real_sub = damper._cached_subspace
        assert real_sub is not None
        transfer_events: list[str] = []

        class _FakeRemoteTensor:
            device = torch.device("meta")

            def __init__(self, inner: torch.Tensor):
                self._inner = inner

            def to(self, *, device=None, dtype=None):
                transfer_events.append("to")
                self.assert_in_pause()
                return self._inner.to(device=device, dtype=dtype)

            def assert_in_pause(self):
                assert events and events[-1] == "enter", "AnchorSubspace.to() must run inside pause_malloc_graph"

        damper._cached_subspace = sps.AnchorSubspace(
            basis=_FakeRemoteTensor(real_sub.basis),  # type: ignore[arg-type]
            mean=_FakeRemoteTensor(real_sub.mean),  # type: ignore[arg-type]
            std=_FakeRemoteTensor(real_sub.std),  # type: ignore[arg-type]
            singular_values=_FakeRemoteTensor(real_sub.singular_values),  # type: ignore[arg-type]
            anchor_count=real_sub.anchor_count,
        )
        events.clear()
        with _patch_model_prefetch(fake_prefetch):
            with mock.patch.object(sps, "_anchor_probe", side_effect=wrapped_probe), \
                    mock.patch.object(sps, "damp_orthogonal_residual", side_effect=wrapped_damp):
                damper({"img": h_in.clone(), "layout": layout}, {"original_block": simple_block})
        self.assertEqual(events, ["enter", "probe", "exit", "inner", "enter", "exit", "enter", "damp", "exit"])
        self.assertEqual(len(transfer_events), 4)
        self.assertEqual(damper._cached_subspace.basis.device, torch.device("cpu"))

        # Offline fallback when comfy.model_prefetch is unavailable returns nullcontext without raising
        with _patch_model_prefetch(None):
            fallback_ctx = sps._pause_malloc_graph()
            self.assertIsInstance(fallback_ctx, nullcontext)
            with fallback_ctx:
                pass

    def test_outer_sample_wrapper_clears_caches_in_finally_and_stages_prefix_on_cpu(self):
        base = make_tiny_patcher(num_layers=3, hidden_size=256)
        text = torch.randn(1, 5, 64)
        src = make_h3_av_latent(tokens=7, h=4, w=6, seed=61)
        tgt = make_h3_av_latent(tokens=12, h=4, w=6, seed=62)
        src_v, src_a = latents.split_h3_latent(src, "test")
        cont, carried_v, carried_a, _ = latents.build_continuation(tgt, src_v, src_a, 22, True)
        end_v = carried_v[:, :, :1].clone()
        end_a = carried_a[..., :2].clone()

        patched, _rec = sps.apply_subspace_drift_damper(
            base,
            rank=8,
            damping=0.50,
            blocks=(1, 2),
            carried_video=carried_v,
            carried_audio=carried_a,
            ending_video=end_v,
            ending_audio=end_a,
        )
        dit_patches = patched.model_options["transformer_options"]["patches_replace"]["dit"]
        patches = [dit_patches[("double_block", 1)], dit_patches[("double_block", 2)]]

        # Verify closure-staged carried/ending tensors reside on CPU
        outer_wrappers = patched.model_options["transformer_options"]["wrappers"]["outer_sample"][sps.METHOD]
        self.assertEqual(len(outer_wrappers), 1)
        wrapper_fn = outer_wrappers[0]
        closure_tensors = [
            cell.cell_contents
            for cell in (wrapper_fn.__closure__ or ())
            if torch.is_tensor(cell.cell_contents)
        ]
        self.assertEqual(len(closure_tensors), 4)
        for t in closure_tensors:
            self.assertEqual(t.device.type, "cpu")

        # 1. Normal completion clears every patch's _cached_subspace
        guider = RealTinyGuider(patched, text)
        noise = types.SimpleNamespace(
            seed=7,
            generate_noise=lambda lat: NestedTensor([torch.randn_like(t) for t in lat["samples"].tensors]),
        )
        sigmas = torch.linspace(1.0, 0.0, 3)
        SamplerCustomAdvanced.execute(noise, guider, object(), sigmas, cont)
        for p in patches:
            self.assertIsNone(p._cached_subspace)

        # 2. Exception inside executor still clears every patch's _cached_subspace via finally
        dummy_sub = sps.compute_anchor_subspace(torch.randn(16, 32), rank=4)
        assert dummy_sub is not None

        def _failing_executor(*args, **kwargs):
            for p in patches:
                p._cached_subspace = dummy_sub
            raise RuntimeError("simulated interrupt")

        with self.assertRaisesRegex(RuntimeError, "simulated interrupt"):
            wrapper_fn(_failing_executor, None, None, None, None)
        for p in patches:
            self.assertIsNone(p._cached_subspace)

    def test_default_matches_collect_diagnostics_bit_identically(self):
        """Default `collect_diagnostics=False` must produce bit-identical outputs to `collect_diagnostics=True`
        across multi-step decreasing-sigma schedules and standalone calls in both float32 and bfloat16.
        """
        layout = PackedLayout(4, 6, 4, 6, 6)
        for dtype in (torch.float32, torch.bfloat16):
            torch.manual_seed(123 if dtype == torch.float32 else 456)
            step_inputs = [torch.randn(layout.seq_len, 128, dtype=dtype) for _ in range(6)]
            step_deltas = [torch.randn(layout.seq_len, 128, dtype=dtype) * 0.25 for _ in range(6)]

            def make_inplace_block(delta):
                def _block(args):
                    x = args["img"]
                    x.add_(delta)
                    return {"img": x}
                return _block

            # 1. Multi-step decreasing-sigma schedule (including a same-sigma CFG branch pair)
            state_def = sps._ForwardMaskState(active=True, sigma=1.0, ctx_tok=2, clean_ctx_tok=2, end_tok=1, run_epoch=1)
            state_diag = sps._ForwardMaskState(active=True, sigma=1.0, ctx_tok=2, clean_ctx_tok=2, end_tok=1, run_epoch=1)
            rec_def = sps.SubspaceDamperReceipt()
            rec_diag = sps.SubspaceDamperReceipt()
            damper_def = sps.SubspaceDriftDamper(
                3, rank=8, damping=0.55, prefix_tokens=2, ending_tokens=1, receipt=rec_def, _mask_state=state_def
            )
            damper_diag = sps.SubspaceDriftDamper(
                3,
                rank=8,
                damping=0.55,
                prefix_tokens=2,
                ending_tokens=1,
                collect_diagnostics=True,
                receipt=rec_diag,
                _mask_state=state_diag,
            )

            sigmas = [1.0, 1.0, 0.8, 0.6, 0.4, 0.2]
            for h_step, d_step, s_val in zip(step_inputs, step_deltas, sigmas):
                state_def.sigma = s_val
                state_diag.sigma = s_val
                out_def = damper_def({"img": h_step.clone(), "layout": layout}, {"original_block": make_inplace_block(d_step)})["img"]
                out_diag = damper_diag({"img": h_step.clone(), "layout": layout}, {"original_block": make_inplace_block(d_step)})["img"]
                self.assertTrue(torch.equal(out_def, out_diag))

            self.assertEqual(rec_def.block_calls, 6)
            self.assertEqual(rec_def.block_calls, rec_diag.block_calls)
            self.assertEqual(rec_def.damped_blocks, rec_diag.damped_blocks)
            self.assertEqual(rec_def.subspace_builds, rec_diag.subspace_builds)
            self.assertEqual(rec_def.captured_ranks, rec_diag.captured_ranks)
            self.assertEqual(rec_def.last_in_subspace_error, 0.0)
            self.assertEqual(rec_def.last_perp_ratio, 1.0)
            self.assertLess(rec_diag.last_in_subspace_error, 1e-5)
            self.assertLess(rec_diag.last_perp_ratio, 1.0)

            # 2. Standalone calls without `_mask_state` (`cur_sigma is None`)
            s_rec_def = sps.SubspaceDamperReceipt()
            s_rec_diag = sps.SubspaceDamperReceipt()
            s_def = sps.SubspaceDriftDamper(
                4, rank=8, damping=0.55, prefix_tokens=2, ending_tokens=1, receipt=s_rec_def
            )
            s_diag = sps.SubspaceDriftDamper(
                4, rank=8, damping=0.55, prefix_tokens=2, ending_tokens=1, collect_diagnostics=True, receipt=s_rec_diag
            )
            for h_step, d_step in zip(step_inputs[:3], step_deltas[:3]):
                out_def = s_def({"img": h_step.clone(), "layout": layout}, {"original_block": make_inplace_block(d_step)})["img"]
                out_diag = s_diag({"img": h_step.clone(), "layout": layout}, {"original_block": make_inplace_block(d_step)})["img"]
                self.assertTrue(torch.equal(out_def, out_diag))
            self.assertEqual(s_rec_def.subspace_builds, s_rec_diag.subspace_builds)
            self.assertEqual(s_rec_def.block_calls, 3)

    def test_regression_zero_diagnostic_projections_and_deferred_anchor_probe(self):
        """Instrument `project_subspace_residual`, `_anchor_probe`, and `.item()` across a 30-step 2-branch CFG
        simulation to verify zero diagnostic projections on every step, zero `_anchor_probe` calls on
        decreasing-sigma steps, single batched CPU transfer in `_anchor_probe`, and preserved cache invalidation.
        """
        torch.manual_seed(77)
        layout = PackedLayout(4, 6, 4, 6, 6)
        h_base = torch.randn(layout.seq_len, 128, dtype=torch.float32)
        delta_base = torch.randn(layout.seq_len, 128, dtype=torch.float32) * 0.2

        def inplace_block(args):
            x = args["img"]
            x.add_(delta_base)
            return {"img": x}

        # Verify `_anchor_probe` uses a single batched transfer with zero `.item()` calls.
        orig_item = torch.Tensor.item
        item_calls = 0

        def count_item(self_t):
            nonlocal item_calls
            item_calls += 1
            return orig_item(self_t)

        sample_2d = h_base[:12]
        with mock.patch.object(torch.Tensor, "item", count_item):
            probe = sps._anchor_probe(sample_2d)
        self.assertEqual(item_calls, 0)
        self.assertEqual(
            probe,
            (
                12,
                128,
                round(float(sample_2d[0, 0]), 5),
                round(float(sample_2d[6, 64]), 5),
                round(float(sample_2d[-1, -1]), 5),
            ),
        )

        # 30-step 2-branch CFG simulation with default `collect_diagnostics=False`
        mask_state = sps._ForwardMaskState(active=True, sigma=1.0, ctx_tok=2, clean_ctx_tok=2, end_tok=1, run_epoch=1)
        rec = sps.SubspaceDamperReceipt()
        damper = sps.SubspaceDriftDamper(
            5, rank=8, damping=0.50, prefix_tokens=2, ending_tokens=1, receipt=rec, _mask_state=mask_state
        )

        sigmas = torch.linspace(1.0, 0.05, 30).tolist()
        proj_per_call: list[int] = []
        probe_on_decreasing: list[int] = []

        with mock.patch.object(sps, "project_subspace_residual", wraps=sps.project_subspace_residual) as m_proj, \
             mock.patch.object(sps, "_anchor_probe", wraps=sps._anchor_probe) as m_probe:
            for step_idx, s_val in enumerate(sigmas):
                mask_state.sigma = s_val
                for branch_idx in range(2):
                    proj_before = m_proj.call_count
                    probe_before = m_probe.call_count
                    damper({"img": h_base.clone(), "layout": layout}, {"original_block": inplace_block})
                    proj_per_call.append(m_proj.call_count - proj_before)
                    if step_idx > 0 and branch_idx == 0:
                        probe_on_decreasing.append(m_probe.call_count - probe_before)

        # Every single block call runs exactly 1 core projection (0 diagnostic projections).
        self.assertEqual(len(proj_per_call), 60)
        self.assertTrue(all(c == 1 for c in proj_per_call))
        # Every decreasing-sigma step (steps 1..29, branch 0) skips `_anchor_probe` completely.
        self.assertEqual(len(probe_on_decreasing), 29)
        self.assertEqual(sum(probe_on_decreasing), 0)
        self.assertEqual(rec.block_calls, 60)
        self.assertEqual(rec.subspace_builds, 1)

        # Even with `collect_diagnostics=True`, `project_subspace_residual` is called only once per block call
        # (reusing `perp` and `damped_perp` intermediates instead of projecting twice more).
        diag_rec = sps.SubspaceDamperReceipt()
        diag_state = sps._ForwardMaskState(active=True, sigma=1.0, ctx_tok=2, clean_ctx_tok=2, end_tok=1, run_epoch=1)
        diag_damper = sps.SubspaceDriftDamper(
            6,
            rank=8,
            damping=0.50,
            prefix_tokens=2,
            ending_tokens=1,
            collect_diagnostics=True,
            receipt=diag_rec,
            _mask_state=diag_state,
        )
        with mock.patch.object(sps, "project_subspace_residual", wraps=sps.project_subspace_residual) as m_proj:
            diag_damper({"img": h_base.clone(), "layout": layout}, {"original_block": inplace_block})
            self.assertEqual(m_proj.call_count, 1)
        self.assertLess(diag_rec.last_in_subspace_error, 1e-5)
        self.assertLess(diag_rec.last_perp_ratio, 1.0)

        # Cache invalidation guardrails: new run_epoch and restarted/non-decreasing sigma with changed anchors rebuild.
        h_changed = h_base + 1.5
        mask_state.run_epoch = 2
        mask_state.sigma = 0.01  # decreasing sigma, but run_epoch changed -> must probe & rebuild
        damper({"img": h_changed.clone(), "layout": layout}, {"original_block": inplace_block})
        self.assertEqual(rec.subspace_builds, 2)

        mask_state.sigma = 1.0  # restarted sampling (non-decreasing sigma) with different anchor -> must probe & rebuild
        damper({"img": h_base.clone(), "layout": layout}, {"original_block": inplace_block})
        self.assertEqual(rec.subspace_builds, 3)


if __name__ == "__main__":
    unittest.main()
