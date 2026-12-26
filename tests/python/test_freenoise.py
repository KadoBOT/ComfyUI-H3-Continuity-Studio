"""Mathematical, statistical, and ComfyUI sampler integration tests for H3 Phase-Stratified FreeNoise."""

from __future__ import annotations

import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.latent_formats  # noqa: E402
import comfy.model_base  # noqa: E402
import comfy.model_patcher  # noqa: E402
import comfy.samplers  # noqa: E402
import comfy.utils  # noqa: E402
from comfy.nested_tensor import NestedTensor  # noqa: E402
from comfy_extras.nodes_custom_sampler import Noise_RandomNoise, SamplerCustomAdvanced  # noqa: E402

from h3_continuity import disk_cache, freenoise, latents, nodes, timing  # noqa: E402


def _make_h3_patcher() -> comfy.model_patcher.ModelPatcher:
    core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
    torch.nn.Module.__init__(core)
    core.diffusion_model = types.SimpleNamespace(patch_size=(1, 2, 2))
    core.latent_format = comfy.latent_formats.MiniMaxH3AV()
    core.model_sampling = types.SimpleNamespace(audio_scale=3.0)
    core.latent_shapes = None
    return comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))


class _NoiseCapturingGuider(comfy.samplers.CFGGuider):
    """Real CFGGuider packing/mask/OUTER_SAMPLE dispatch on CPU, capturing the exact noise seen inside outer_sample."""

    def __init__(self, model):
        super().__init__(model)
        self.seen_noises = []
        self.seen_seeds = []
        self.seen_shapes = []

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
        self.seen_seeds.append(seed)
        self.seen_shapes.append(latent_shapes)
        if latent_shapes is not None and len(latent_shapes) > 1:
            v_n, a_n = comfy.utils.unpack_latents(noise, latent_shapes)
            self.seen_noises.append((v_n.clone(), a_n.clone()))
        else:
            self.seen_noises.append(noise.clone())
        # Perturb everything by noise so frozen-region restoration is actively verified.
        out = latent_image + 0.25 * noise
        if denoise_mask is not None:
            out = out * denoise_mask + (latent_image + 1e-6) * (1.0 - denoise_mask)
        if callback is not None:
            callback(0, out, out, max(1, len(sigmas) - 1))
        return out


def _pearson_corr(a: torch.Tensor, b: torch.Tensor) -> float:
    af = a.detach().float().reshape(-1)
    bf = b.detach().float().reshape(-1)
    af = af - af.mean()
    bf = bf - bf.mean()
    denom = (af.norm() * bf.norm()).clamp_min(1e-12)
    return float(torch.dot(af, bf) / denom)


class H3FreeNoiseMathAndStatsTests(unittest.TestCase):
    def test_500_token_marginal_normal_mean_and_unit_variance(self):
        """Across 500 tokens (1,700 frames), marginal mean ~ 0 (|mean| < 0.02) and std ~ 1 (|std - 1| < 0.02)."""
        for win_tok in (15, 30):
            with self.subTest(window_tokens=win_tok):
                out = freenoise.build_freenoise_video_latent(
                    (1, 24, 500, 12, 16),
                    seed=20261226,
                    window_tokens=win_tok,
                )
                self.assertEqual(tuple(out.shape), (1, 24, 500, 12, 16))
                mean = float(out.mean().item())
                std = float(out.std(unbiased=False).item())
                self.assertLess(abs(mean), 0.02, f"Expected |mean| < 0.02, got {mean:.5f}")
                self.assertLess(abs(std - 1.0), 0.02, f"Expected |std - 1| < 0.02, got {std:.5f}")

                # Also verify per-token marginal unit variance across both pure and blended overlap tokens.
                per_tok_std = out.std(dim=(0, 1, 3, 4), unbiased=False)
                self.assertLess(abs(float(per_tok_std.mean().item()) - 1.0), 0.02)
                self.assertGreater(float(per_tok_std.min().item()), 0.90)
                self.assertLess(float(per_tok_std.max().item()), 1.10)

    def test_rho_eq_1_correlation_guard_when_blended_permutations_collide(self):
        """When two overlapping permutations select the exact same base cycle (rho = 1), variance stays 1.0."""
        # 1. Direct pairwise spherical_blend with index collision vs distinct indices.
        gen = torch.Generator(device="cpu").manual_seed(777)
        eps_a = torch.randn((1, 24, 10, 16, 16), generator=gen)
        eps_b = torch.randn((1, 24, 10, 16, 16), generator=gen)

        distinct = freenoise.spherical_blend(eps_a, eps_b, 0.5, 0.5, idx_a=0, idx_b=1)
        self.assertLess(abs(float(distinct.std(unbiased=False).item()) - 1.0), 0.02)

        # Without a rho=1 guard, (0.5*a + 0.5*a)/sqrt(0.5^2 + 0.5^2) = sqrt(2)*a (std ~ 1.414!).
        collided_idx = freenoise.spherical_blend(eps_a, eps_a, 0.5, 0.5, idx_a=2, idx_b=2)
        self.assertTrue(torch.allclose(collided_idx, eps_a, atol=1e-6))
        self.assertLess(abs(float(collided_idx.std(unbiased=False).item()) - 1.0), 0.02)

        # Automatic shared-storage detection even without explicit idx_a/idx_b:
        collided_auto = freenoise.spherical_blend(eps_a, eps_a, 0.6, 0.8)
        self.assertTrue(torch.allclose(collided_auto, eps_a, atol=1e-6))

        # 2. Full 500-token sequence with forced overlap cycle collisions on EVERY window transition:
        # M = 3 cycles (15 tokens), O = 1 cycle (5 tokens), stride = 2 cycles (10 tokens).
        # Window k ends with cycle `2`, Window k+1 starts with cycle `2` -> 100% overlap collision (rho = 1)!
        colliding_perms = [(0, 1, 2), (2, 0, 1)]
        sched = freenoise.build_freenoise_schedule(
            500,
            seed=99,
            window_tokens=15,
            overlap_tokens=5,
            cycle_permutations=colliding_perms,
        )
        # Every single row of schedule.weights must maintain exact unit L2 norm 1.0.
        row_norms = torch.linalg.vector_norm(sched.weights, ord=2, dim=1)
        self.assertTrue(torch.allclose(row_norms, torch.ones_like(row_norms), atol=1e-6))

        out_collided = freenoise.build_freenoise_video_latent(
            (1, 24, 500, 12, 16),
            seed=99,
            window_tokens=15,
            overlap_tokens=5,
            cycle_permutations=colliding_perms,
        )
        self.assertLess(abs(float(out_collided.mean().item())), 0.02)
        self.assertLess(abs(float(out_collided.std(unbiased=False).item()) - 1.0), 0.02)

        # Specifically isolate the colliding overlap tokens (cycles 2, 4, 6, ... -> tokens [10..14], [20..24], ...):
        overlap_mask = (torch.arange(500) // 5 >= 2) & (((torch.arange(500) // 5) % 2) == 0)
        overlap_slice = out_collided[:, :, overlap_mask]
        self.assertLess(abs(float(overlap_slice.mean().item())), 0.02)
        self.assertLess(abs(float(overlap_slice.std(unbiased=False).item()) - 1.0), 0.02)

    def test_strict_h3_mod5_phase_preservation_and_phase_offset(self):
        """Phase-0 (1f keyframe) and Phases 1..4 (4f motion) live in strictly disjoint base subspaces."""
        m_cycles = 6
        win_tok = m_cycles * 5
        # Construct an orthogonal phase-tagged base bank: canonical token `5*m + p` is non-zero
        # ONLY on channels `c % 5 == p`. Any cross-phase bleed shows up immediately as non-zero energy.
        bank = torch.zeros((1, 25, win_tok, 4, 4), dtype=torch.float32)
        gen = torch.Generator(device="cpu").manual_seed(1234)
        for m in range(m_cycles):
            for p in range(5):
                ch_mask = [c for c in range(25) if c % 5 == p]
                bank[:, ch_mask, 5 * m + p] = torch.randn((1, len(ch_mask), 4, 4), generator=gen)

        for phase_offset in (0, 2, 4):
            with self.subTest(phase_offset=phase_offset):
                out = freenoise.build_freenoise_video_latent(
                    (1, 25, 500, 4, 4),
                    seed=31415,
                    window_tokens=win_tok,
                    phase_offset=phase_offset,
                    base_bank=bank,
                )
                for t in range(500):
                    expected_phase = (t + phase_offset) % 5
                    other_channels = [c for c in range(25) if c % 5 != expected_phase]
                    own_channels = [c for c in range(25) if c % 5 == expected_phase]
                    bleed = float(out[:, other_channels, t].abs().max().item())
                    signal = float(out[:, own_channels, t].abs().max().item())
                    self.assertEqual(bleed, 0.0, f"Cross-phase bleed {bleed} at token {t}")
                    self.assertGreater(signal, 0.1, f"Missing phase-{expected_phase} signal at token {t}")

    def test_zero_adjacent_token_and_zero_adjacent_cycle_duplicate_stutter(self):
        """No adjacent tokens (t, t+1) or adjacent 17f cycles (t, t+5) ever duplicate across 500 tokens."""
        for win_tok in (15, 20, 30):
            with self.subTest(window_tokens=win_tok):
                out = freenoise.build_freenoise_video_latent(
                    (1, 24, 500, 8, 8),
                    seed=8675309,
                    window_tokens=win_tok,
                )
                # 1. Adjacent tokens (t vs t+1): distinct phases -> uncorrelated & never equal.
                adj_tok_corrs = [_pearson_corr(out[:, :, t], out[:, :, t + 1]) for t in range(499)]
                self.assertLess(max(abs(c) for c in adj_tok_corrs), 0.15)
                self.assertLess(abs(sum(adj_tok_corrs) / len(adj_tok_corrs)), 0.02)

                # 2. Adjacent 5-token cycles (t vs t+5, same H3 phase p): never duplicate / stutter.
                sched = freenoise.build_freenoise_schedule(500, seed=8675309, window_tokens=win_tok)
                for t in range(495):
                    w_diff = float((sched.weights[t] - sched.weights[t + 5]).norm().item())
                    self.assertGreater(w_diff, 0.15, f"Adjacent cycle weight stutter at token {t} -> {t + 5}")
                    t_diff = float((out[:, :, t] - out[:, :, t + 5]).abs().max().item())
                    self.assertGreater(t_diff, 0.5, f"Adjacent cycle tensor duplicate at token {t} -> {t + 5}")

    def test_bounded_long_range_background_anchor_correlation_vs_iid_white_noise(self):
        """Distant window means preserve strong low-frequency anchor correlation vs ~0 for i.i.d. white noise,
        while local per-token trajectory remains non-periodic (bounded pointwise correlation < 1)."""
        win_tok = 30
        fn_vid = freenoise.build_freenoise_video_latent(
            (1, 24, 500, 12, 16),
            seed=4242,
            window_tokens=win_tok,
        )
        iid_vid = freenoise.build_freenoise_video_latent(
            (1, 24, 500, 12, 16),
            seed=4242,
            window_tokens=0,  # i.i.d. white noise baseline
        )

        fn_anchor = fn_vid[:, :, :win_tok].mean(dim=2)
        iid_anchor = iid_vid[:, :, :win_tok].mean(dim=2)

        # Compare distant windows (tokens 160..490) against opening anchor window (tokens 0..30).
        fn_distant_corrs = []
        iid_distant_corrs = []
        fn_pointwise_corrs = []
        for start in (160, 240, 320, 400, 460):
            fn_win_mean = fn_vid[:, :, start : start + win_tok].mean(dim=2)
            iid_win_mean = iid_vid[:, :, start : start + win_tok].mean(dim=2)
            fn_distant_corrs.append(_pearson_corr(fn_anchor, fn_win_mean))
            iid_distant_corrs.append(_pearson_corr(iid_anchor, iid_win_mean))
            fn_pointwise_corrs.append(_pearson_corr(fn_vid[:, :, :win_tok], fn_vid[:, :, start : start + win_tok]))

        # FreeNoise preserves strong long-range window-mean background anchor (~0.80+) vs i.i.d. (~0.0).
        self.assertGreater(sum(fn_distant_corrs) / len(fn_distant_corrs), 0.78)
        self.assertGreater(min(fn_distant_corrs), 0.70)
        self.assertLess(max(abs(c) for c in iid_distant_corrs), 0.10)
        # Pointwise token-by-token correlation stays strictly bounded below 0.85 (shuffled, non-looping!).
        self.assertLess(max(fn_pointwise_corrs), 0.85)

    def test_deterministic_seed_reproducibility_and_zero_global_rng_pollution(self):
        """Reproducible across global RNG states, supports uint64 ComfyUI seeds, and never mutates torch RNG."""
        torch.manual_seed(13579)
        rng_before = torch.get_rng_state().clone()

        a1 = freenoise.build_freenoise_video_latent((1, 24, 67, 4, 6), seed=999999, window_tokens=15)
        av1 = freenoise.build_freenoise_av_noise(
            (torch.zeros(1, 24, 37, 4, 6), torch.zeros(1, 32, 2, 207)),
            seed=(1 << 64) - 5,
            window_tokens=15,
            reschedule_audio=True,
        )
        rng_after = torch.get_rng_state()
        self.assertTrue(torch.equal(rng_before, rng_after), "FreeNoise mutated global PyTorch CPU RNG state!")

        # Perturb global RNG completely differently and verify bit-for-bit identical output.
        torch.manual_seed(24680)
        _ = torch.randn(128)
        a2 = freenoise.build_freenoise_video_latent((1, 24, 67, 4, 6), seed=999999, window_tokens=15)
        av2 = freenoise.build_freenoise_av_noise(
            (torch.zeros(1, 24, 37, 4, 6), torch.zeros(1, 32, 2, 207)),
            seed=(1 << 64) - 5,
            window_tokens=15,
            reschedule_audio=True,
        )
        self.assertTrue(torch.equal(a1, a2))
        self.assertTrue(torch.equal(av1[0], av2[0]))
        self.assertTrue(torch.equal(av1[1], av2[1]))

        # Distinct high-uint64 ComfyUI seeds (>= 2**63) must NOT clamp/collide to INT64_MAX!
        hi_a = freenoise.build_freenoise_video_latent((1, 24, 15, 4, 4), seed=(1 << 63) + 11, window_tokens=15)
        hi_b = freenoise.build_freenoise_video_latent((1, 24, 15, 4, 4), seed=(1 << 63) + 12, window_tokens=15)
        self.assertFalse(torch.equal(hi_a, hi_b))

    def test_dtypes_fp16_bf16_fp32_and_frozen_context_mask_safety(self):
        """Safe across fp16/bf16/fp32 and strictly zeros :ctx_tok, ending_tokens, and noise_mask == 0."""
        for dt in (torch.float32, torch.float16, torch.bfloat16):
            with self.subTest(dtype=dt):
                vid = torch.zeros((1, 24, 62, 6, 8), dtype=dt)
                aud = torch.zeros((1, 32, 2, timing.ticks_for_frames(timing.frames_for_tokens(62))), dtype=dt)
                # Build real H3 continuation + ending pin latent (`39f` = 12 tokens prefix, `22f` = 7 tokens ending).
                src_v = torch.ones((1, 24, 37, 6, 8), dtype=dt) * 0.75
                src_a = torch.ones((1, 32, 2, timing.ticks_for_frames(124)), dtype=dt) * -0.5
                cont_lat, carried_v, carried_a, carried_ticks = latents.build_continuation(
                    {"samples": NestedTensor((vid, aud))},
                    src_v,
                    src_a,
                    context_frames=39,
                    carry_audio=True,
                )
                cont_lat, ending_v, ending_a = latents.build_ending(
                    cont_lat,
                    src_v,
                    src_a,
                    context_frames=22,
                    carry_audio=True,
                    start_frames=39,
                )

                for sync_audio in (False, True):
                    av_noise = freenoise.build_freenoise_av_noise(
                        cont_lat,
                        seed=555,
                        window_tokens=15,
                        reschedule_audio=sync_audio,
                    )
                    vn, an = av_noise.unbind()
                    self.assertEqual(vn.dtype, dt)
                    self.assertEqual(an.dtype, dt)
                    self.assertTrue(bool(torch.isfinite(vn).all()))
                    self.assertTrue(bool(torch.isfinite(an).all()))

                    # Frozen prefix (:12) and frozen ending (-7:) have exact 0.0 noise (carryErr == 0.0).
                    self.assertEqual(float(vn[:, :, :12].abs().max().item()), 0.0)
                    self.assertEqual(float(vn[:, :, -7:].abs().max().item()), 0.0)
                    self.assertEqual(float(an[..., :carried_ticks].abs().max().item()), 0.0)
                    end_start = timing.audio_tail_start(
                        timing.frames_for_tokens(62), int(an.shape[-1]), 22
                    )
                    self.assertEqual(
                        float(an[..., end_start : end_start + ending_a.shape[-1]].abs().max().item()),
                        0.0,
                    )
                    # Free interior tokens [12:-7] remain unit-variance Gaussian.
                    free_v = vn[:, :, 12:-7].float()
                    self.assertLess(abs(float(free_v.std(unbiased=False).item()) - 1.0), 0.03)

    def test_audio_default_independent_vs_synced_40hz_rescheduling(self):
        """reschedule_audio=False avoids periodic audio anchor echo; reschedule_audio=True syncs 40 Hz cycles."""
        vid = torch.zeros((1, 24, 150, 4, 4))
        frames = timing.frames_for_tokens(150)
        aud = torch.zeros((1, 32, 2, timing.ticks_for_frames(frames)))

        _, a_indep = freenoise.build_freenoise_av_noise(
            (vid, aud), seed=101, window_tokens=15, reschedule_audio=False
        )
        _, a_sync = freenoise.build_freenoise_av_noise(
            (vid, aud), seed=101, window_tokens=15, reschedule_audio=True
        )

        # Both preserve marginal N(0, 1) across 40 Hz ticks.
        self.assertLess(abs(float(a_indep.mean().item())), 0.02)
        self.assertLess(abs(float(a_indep.std(unbiased=False).item()) - 1.0), 0.02)
        self.assertLess(abs(float(a_sync.mean().item())), 0.02)
        self.assertLess(abs(float(a_sync.std(unbiased=False).item()) - 1.0), 0.02)

        # 15 video tokens = 3 cycles = 51 frames = 85 exact 40 Hz audio ticks!
        # Synced audio preserves window-mean anchor across 85-tick windows; independent default does not echo.
        indep_c = _pearson_corr(a_indep[..., :85].mean(dim=-1), a_indep[..., 400:485].mean(dim=-1))
        sync_c = _pearson_corr(a_sync[..., :85].mean(dim=-1), a_sync[..., 400:485].mean(dim=-1))
        self.assertLess(abs(indep_c), 0.15)
        self.assertGreater(sync_c, 0.75)

    def test_freenoise_window_zero_exact_passthrough(self):
        """window == 0 is an exact pass-through across tensor builders, ModelPatcher, H3C_Sequence, and ContinuationModel."""
        base_v = torch.randn(1, 24, 22, 4, 4)
        base_a = torch.randn(1, 32, 2, 125)
        out_v = freenoise.build_freenoise_video_latent(base_v, seed=1, window_tokens=0, base_noise=base_v)
        self.assertTrue(torch.equal(out_v, base_v))

        nested_in = NestedTensor((base_v, base_a))
        out_av = freenoise.build_freenoise_av_noise(
            {"samples": nested_in}, seed=1, window_frames=0, base_noise=nested_in
        )
        self.assertIs(out_av, nested_in)

        base_model = _make_h3_patcher()
        self.assertIs(freenoise.patch_model_freenoise(base_model, window_frames=0), base_model)
        self.assertIs(freenoise.patch_model_freenoise(base_model, window_tokens=0), base_model)

        # H3C_Sequence + H3C_Continue + H3C_ContinuationModel exact pass-through when freenoise_window == 0:
        tmp = tempfile.mkdtemp(prefix="h3c-fn-seq-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with mock.patch.object(nodes, "sequences_root", return_value=tmp):
            seq_default = nodes.H3C_Sequence.execute("demo", -1).args
            seq_zero = nodes.H3C_Sequence.execute("demo", -1, freenoise_window=0).args
            self.assertEqual(seq_default[0].freenoise_window, 0)
            self.assertEqual(seq_zero[0].freenoise_window, 0)
            self.assertEqual(seq_default[3], seq_zero[3])
            self.assertEqual(
                nodes.H3C_Sequence.fingerprint_inputs("demo", -1),
                nodes.H3C_Sequence.fingerprint_inputs("demo", -1, freenoise_window=0),
            )
            self.assertNotEqual(
                nodes.H3C_Sequence.fingerprint_inputs("demo", -1, freenoise_window=0),
                nodes.H3C_Sequence.fingerprint_inputs("demo", -1, freenoise_window=102),
            )

            lat = {"samples": NestedTensor((torch.zeros(1, 24, 37, 4, 4), torch.zeros(1, 32, 2, 207)))}
            _, _, _, plan_zero, _ = nodes.H3C_Continue.execute(seq_zero[0], lat, "39", True).args
            self.assertEqual(plan_zero.freenoise_window, 0)
            picked = nodes.H3C_ContinuationModel.execute(base_model, plan_zero).args[0]
            self.assertIs(picked, base_model)

            # Non-zero freenoise_window on H3C_Sequence propagates through H3C_Continue -> H3C_ContinuationModel!
            seq_fn = nodes.H3C_Sequence.execute("demo", -1, freenoise_window=102).args[0]
            self.assertEqual(seq_fn.freenoise_window, 102)
            _, _, _, plan_fn, _ = nodes.H3C_Continue.execute(seq_fn, lat, "39", True).args
            self.assertEqual(plan_fn.freenoise_window, 102)
            patched = nodes.H3C_ContinuationModel.execute(base_model, plan_fn).args[0]
            self.assertIsNot(patched, base_model)
            self.assertEqual(patched.model_options["h3c_freenoise"]["window_tokens"], 30)
            self.assertNotIn("h3c_freenoise", base_model.model_options)

    def test_sampler_custom_advanced_outer_sample_and_custom_noise_cpu_compatibility(self):
        """Real CPU SamplerCustomAdvanced execution works identically via patch_model_freenoise + RandomNoise
        and via H3FreeNoise CustomNoise, preserving carryErr == 0.0 and H3C_DiskCache hashing."""
        total_frames = 243  # 17*14 + 5 -> 72 video tokens
        tok = timing.tokens_for_frames(total_frames)
        ticks = timing.ticks_for_frames(total_frames)
        prev_v = torch.randn(1, 24, timing.tokens_for_frames(124), 4, 4)
        prev_a = torch.randn(1, 32, 2, timing.ticks_for_frames(124))
        raw_lat = {"samples": NestedTensor((torch.zeros(1, 24, tok, 4, 4), torch.zeros(1, 32, 2, ticks)))}
        cont_lat, carried_v, carried_a, carried_ticks = latents.build_continuation(
            raw_lat, prev_v, prev_a, context_frames=39, carry_audio=True
        )
        sigmas = torch.linspace(1.0, 0.0, 5)

        def _fake_preview_cb(model, steps, x0_out):
            def _cb(step, x0, x, total):
                x0_out["x0"] = x0
            return _cb

        # Path A: ModelPatcher OUTER_SAMPLE (`patch_model_freenoise`) + standard `Noise_RandomNoise(seed)`
        base_model = _make_h3_patcher()
        fn_model = freenoise.patch_model_freenoise(base_model, window_tokens=15, overlap_tokens=5)
        # Re-patching replaces cleanly rather than stacking two OUTER_SAMPLE wrappers.
        fn_model = freenoise.patch_model_freenoise(fn_model, window_tokens=15, overlap_tokens=5)
        guider_a = _NoiseCapturingGuider(fn_model)
        guider_a.set_cfg(1.0)
        with mock.patch("latent_preview.prepare_callback", side_effect=_fake_preview_cb):
            out_a, _ = SamplerCustomAdvanced.execute(
                Noise_RandomNoise(77), guider_a, object(), sigmas, cont_lat
            ).args

        # Path B: Direct `H3FreeNoise` CustomNoise object + unpatched `ModelPatcher` (zero global RNG mutation!)
        guider_b = _NoiseCapturingGuider(base_model)
        guider_b.set_cfg(1.0)
        custom_noise = freenoise.make_custom_noise(77, window_tokens=15, overlap_tokens=5)
        # Verify H3C_DiskCache hashes H3FreeNoise natively via dataclass content_digest!
        d1 = disk_cache.content_digest(custom_noise)
        d2 = disk_cache.content_digest(freenoise.make_custom_noise(77, window_tokens=30))
        self.assertNotEqual(d1, d2)

        torch.manual_seed(54321)
        rng_before = torch.get_rng_state().clone()
        with mock.patch("latent_preview.prepare_callback", side_effect=_fake_preview_cb):
            out_b, _ = SamplerCustomAdvanced.execute(
                custom_noise, guider_b, object(), sigmas, cont_lat
            ).args
        self.assertTrue(torch.equal(torch.get_rng_state(), rng_before))

        # Both paths feed the exact same FreeNoise-rescheduled video & audio noise to outer_sample!
        seen_va, seen_aa = guider_a.seen_noises[0]
        seen_vb, seen_ab = guider_b.seen_noises[0]
        self.assertTrue(torch.equal(seen_va, seen_vb))
        self.assertTrue(torch.equal(seen_aa, seen_ab))
        # Frozen 12-token prefix and carried audio ticks received exact zero noise:
        self.assertEqual(float(seen_va[:, :, :12].abs().max().item()), 0.0)
        self.assertEqual(float(seen_aa[..., :carried_ticks].abs().max().item()), 0.0)
        # Carry error on output latents is strictly 0.0:
        out_va, out_aa = out_a["samples"].unbind()
        self.assertEqual(
            latents.carried_difference(out_va, out_aa, carried_v, carried_a),
            0.0,
        )
        # Unpatched base_model remained completely clean of FreeNoise options/wrappers:
        self.assertNotIn("h3c_freenoise", base_model.model_options)

    def test_exhaustive_fallback_permutations_and_extreme_lengths_and_batches(self):
        """Constructive fallback satisfies all anti-stutter invariants; handles 5f..2,040f and B > 1."""
        for m_cycles in range(3, 10):
            prev = tuple(range(m_cycles))
            for ov_cycles in range(0, m_cycles):
                strict = m_cycles >= ov_cycles + 3 and ov_cycles >= 1
                for hint in range(m_cycles + 3):
                    cand = freenoise._fallback_next_permutation(prev, m_cycles, ov_cycles, hint)
                    self.assertEqual(sorted(cand), list(range(m_cycles)))
                    self.assertTrue(
                        freenoise._valid_next_permutation(prev, cand, m_cycles, ov_cycles, strict),
                        f"Invalid fallback {cand} for M={m_cycles}, O={ov_cycles}, hint={hint}",
                    )

        # Short (1, 2=5f, 7=22f) and ultra-long (600 tokens = 2,040 frames) + multi-batch (B=2):
        for t_len in (1, 2, 7, 600):
            v = freenoise.build_freenoise_video_latent((2, 24, t_len, 4, 4), seed=333, window_tokens=30)
            self.assertEqual(tuple(v.shape), (2, 24, t_len, 4, 4))
            self.assertFalse(torch.equal(v[0], v[1]), "Batch items 0 and 1 must be independent draws")
        v_long = freenoise.build_freenoise_video_latent((1, 24, 600, 6, 8), seed=333, window_tokens=30)
        self.assertLess(abs(float(v_long.mean().item())), 0.02)
        self.assertLess(abs(float(v_long.std(unbiased=False).item()) - 1.0), 0.02)

    def test_composable_with_continuity_protection_in_both_wrapper_orders(self):
        """patch_model_freenoise composes cleanly with H3C_ContinuityProtection in either order."""
        from h3_continuity import protection
        from tests.python.test_protection_latent import carried
        from tests.python.test_protection_sampling import CpuGuider

        for order in ("freenoise_first", "protection_first"):
            with self.subTest(order=order):
                latent, segment, front = carried()
                prepared, originals = protection.prepare_latent(latent, segment, front)
                base = _make_h3_patcher()
                descriptor = {"method": protection.METHOD, "source_stamp": [1, 2]}
                with mock.patch.object(protection, "_current_source"):
                    if order == "freenoise_first":
                        m_fn = freenoise.patch_model_freenoise(base, window_tokens=15)
                        model, receipt = protection.patch_model(
                            m_fn, prepared, segment, originals, front, descriptor
                        )
                    else:
                        m_prot, receipt = protection.patch_model(
                            base, prepared, segment, originals, front, descriptor
                        )
                        model = freenoise.patch_model_freenoise(m_prot, window_tokens=15)

                    segment.protection_receipt = receipt
                    prepared[protection.RECEIPT_KEY] = receipt
                    guider = CpuGuider(model)
                    guider.set_cfg(1.0)

                    def _prep_cb(m, steps, output):
                        def _cap(i, x0, x, total):
                            output["x0"] = x0
                        return _cap

                    with mock.patch("latent_preview.prepare_callback", side_effect=_prep_cb):
                        normal, _ = SamplerCustomAdvanced.execute(
                            Noise_RandomNoise(19), guider, object(), torch.linspace(1.0, 0.0, 5), prepared
                        ).args

                self.assertTrue(receipt.complete)
                validated = protection.validate_save(segment, normal)
                self.assertEqual(validated["method"], protection.METHOD)
                self.assertTrue(torch.equal(normal["samples"].tensors[0][:, :, :12], originals))


if __name__ == "__main__":
    unittest.main()
