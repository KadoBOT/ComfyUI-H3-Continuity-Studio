"""CPU unit and integration tests for Veda-compatible Context-Contrastive STG (continuity_stg.py)."""

from __future__ import annotations

import copy
import types
import unittest
from unittest import mock

import torch
import torch.nn as nn

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.latent_formats
import comfy.model_base
import comfy.model_patcher
import comfy.model_sampling
import comfy.utils
from comfy.ldm.minimax.model import PackedLayout
from comfy.nested_tensor import NestedTensor
from comfy_extras.nodes_custom_sampler import SamplerCustomAdvanced

from h3_continuity import continuity_stg, nodes, protection, timing
from tests.python.test_protection_attention import tiny_model
from tests.python.test_protection_latent import carried
from tests.python.test_protection_sampling import CpuGuider


def _plan(carried_frames: int = 39, total_frames: int = 124, *, latent_size=(4, 4), ending_tok: int = 0):
    ctx_tok = timing.tokens_for_frames(carried_frames) if carried_frames > 0 else 0
    carried_video = torch.randn(1, 24, ctx_tok, *latent_size) if ctx_tok > 0 else None
    ending_video = torch.randn(1, 24, ending_tok, *latent_size) if ending_tok > 0 else None
    return nodes.SegmentPlan(
        sequence=None,
        context_frames=carried_frames,
        carried_ticks=0,
        frames=total_frames,
        latent_size=latent_size,
        carried_video=carried_video,
        carried_audio=None,
        ending_video=ending_video,
    )


class _MockVedaAttn(nn.Module):
    """Simulates a VedaSparseAttention-patched DiT attention layer (custom attn.forward)."""

    def __init__(self):
        super().__init__()
        self.veda_calls = 0

    def forward(self, h: torch.Tensor, ctx_rows: int, gen_start: int, gen_end: int) -> torch.Tensor:
        self.veda_calls += 1
        # Cross-frame continuity signal: generated tokens read spatial layout deviation of prefix tokens
        # from their spatiotemporal mean, plus a sharp temporal structure residual on generated tokens.
        out = torch.zeros_like(h)
        if ctx_rows > 0 and gen_end > gen_start:
            ctx = h[0:ctx_rows]
            ctx_centered = ctx - ctx.mean(dim=0, keepdim=True)
            gen_len = gen_end - gen_start
            # Tile prefix spatial-layout pattern across generated tokens
            repeats = (gen_len + ctx_rows - 1) // ctx_rows
            transferred = ctx_centered.repeat(repeats, 1)[:gen_len]
            out[gen_start:gen_end] = 0.85 * transferred
        if gen_end > gen_start:
            # Temporal motion/structure update intrinsic to generated tokens
            gen_slice = h[gen_start:gen_end]
            out[gen_start:gen_end] = out[gen_start:gen_end] + 0.45 * torch.tanh(gen_slice * 1.5)
        return out


class _MockDoubleBlock(nn.Module):
    def __init__(self, ctx_rows: int, gen_start: int, gen_end: int):
        super().__init__()
        self.attn = _MockVedaAttn()
        self.ctx_rows = ctx_rows
        self.gen_start = gen_start
        self.gen_end = gen_end

    def forward(self, h, t_emb, mod_segments, rope_freqs, transformer_options=None, attention=None):
        return h + self.attn(h, self.ctx_rows, self.gen_start, self.gen_end)


class _MockH3DiT(nn.Module):
    """Deterministic mock MiniMax H3 DiT dispatching patches_replace['dit'][('double_block', i)]."""

    def __init__(self, num_layers: int = 4, latent_t: int = 37, ctx_tok: int = 12, lat_h: int = 4, lat_w: int = 4):
        super().__init__()
        self.patch_size = (1, 2, 2)
        self.latent_t = latent_t
        self.ctx_tok = ctx_tok
        self.lat_h = lat_h
        self.lat_w = lat_w
        self.hp = lat_h // 2
        self.wp = lat_w // 2
        self.ft = self.hp * self.wp
        self.text_len = 4
        self.audio_t = 8
        self.layout = PackedLayout(self.text_len, latent_t, lat_h, lat_w, self.audio_t)
        va, vb, _ = next(s for s in self.layout.segments if s[2] == "video")
        self.va = va
        self.vb = vb
        ctx_rows = ctx_tok * self.ft
        # Place text/audio before va properly by passing relative slices via va
        self.blocks = nn.ModuleList(
            [_MockDoubleBlock(va + ctx_rows, va + ctx_rows, vb) for _ in range(num_layers)]
        )
        # Fix _MockDoubleBlock slice start to va..va+ctx_rows:
        for blk in self.blocks:
            blk.va = va
            blk.ctx_end = va + ctx_rows
        self.forward_calls = 0
        self.hallucination_bias = None

    def run_forward(self, video_x: torch.Tensor, timestep: torch.Tensor, transformer_options: dict | None = None,
                    denoise_mask: torch.Tensor | None = None) -> torch.Tensor:
        self.forward_calls += 1
        topts = dict(transformer_options or {})
        topts["minimax_h3_layout"] = self.layout
        b, c, t, h, w = video_x.shape
        assert b == 1 and t == self.latent_t and h == self.lat_h and w == self.lat_w
        d_dim = c * 4  # 2x2 spatial patchify: [T, hp, wp, 24*4=96]
        patched = (
            video_x[0]
            .permute(1, 2, 3, 0)
            .reshape(t, self.hp, 2, self.wp, 2, c)
            .permute(0, 1, 3, 2, 4, 5)
            .reshape(t * self.ft, d_dim)
        )
        seq = torch.zeros(self.layout.seq_len, d_dim, dtype=video_x.dtype, device=video_x.device)
        seq[self.va:self.vb] = patched

        blocks_replace = (topts.get("patches_replace") or {}).get("dit") or {}
        for i, blk in enumerate(self.blocks):
            topts["block_index"] = i

            def _raw_block(img_h, _blk=blk):
                out = torch.zeros_like(img_h)
                if _blk.ctx_end > _blk.va and _blk.gen_end > _blk.gen_start:
                    ctx = img_h[_blk.va:_blk.ctx_end]
                    ctx_centered = ctx - ctx.mean(dim=0, keepdim=True)
                    gen_len = _blk.gen_end - _blk.gen_start
                    ctx_len = _blk.ctx_end - _blk.va
                    repeats = (gen_len + ctx_len - 1) // ctx_len
                    out[_blk.gen_start:_blk.gen_end] = 0.85 * ctx_centered.repeat(repeats, 1)[:gen_len]
                if _blk.gen_end > _blk.gen_start:
                    _blk.attn.veda_calls += 1
                    gen_slice = img_h[_blk.gen_start:_blk.gen_end]
                    out[_blk.gen_start:_blk.gen_end] += 0.45 * torch.tanh(gen_slice * 1.5)
                # Mutate img_h in place just like real MiniMaxH3Model.DiTBlock._mod_gate (x[a:b].addcmul_)!
                img_h.add_(out)
                return img_h

            if ("double_block", i) in blocks_replace:
                def block_wrap(b_args, _fn=_raw_block):
                    return {"img": _fn(b_args["img"])}

                seq = blocks_replace[("double_block", i)](
                    {
                        "img": seq,
                        "t_emb": timestep,
                        "mod_segments": [],
                        "rope_freqs": None,
                        "layout": self.layout,
                        "transformer_options": topts,
                    },
                    {"original_block": block_wrap},
                )["img"]
            else:
                seq = _raw_block(seq)

        vid_tokens = seq[self.va:self.vb]
        unpatched = (
            vid_tokens.reshape(t, self.hp, self.wp, 2, 2, c)
            .permute(5, 0, 1, 3, 2, 4)
            .reshape(1, c, t, h, w)
        )
        vel = unpatched
        if self.hallucination_bias is not None:
            vel = vel + self.hallucination_bias.to(device=vel.device, dtype=vel.dtype)
        if denoise_mask is not None:
            vel = vel * denoise_mask.to(device=vel.device, dtype=vel.dtype)
        return vel


class _MockCore(nn.Module):
    def __init__(self, dit: _MockH3DiT, use_const_sampling: bool):
        super().__init__()
        self.diffusion_model = dit
        self.latent_shapes = None
        self.model_sampling = _ConstSampling() if use_const_sampling else types.SimpleNamespace(audio_scale=1.0)
        self._use_const = use_const_sampling

    def apply_model(self, x_in, timestep, **c):
        vel = self.diffusion_model.run_forward(
            x_in,
            timestep,
            transformer_options=c.get("transformer_options"),
            denoise_mask=c.get("denoise_mask"),
        )
        if self._use_const:
            return self.model_sampling.calculate_denoised(timestep, vel.float(), x_in)
        return vel


def _make_mock_patcher(num_layers: int = 4, latent_t: int = 37, ctx_tok: int = 12, *, use_const_sampling: bool = False):
    dit = _MockH3DiT(num_layers=num_layers, latent_t=latent_t, ctx_tok=ctx_tok)
    core = _MockCore(dit, use_const_sampling=use_const_sampling)
    patcher = comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))
    return patcher, dit


class _ConstSampling(comfy.model_sampling.CONST):
    audio_scale = 1.0


class ContinuityStgSchemaAndPassthroughTest(unittest.TestCase):
    def test_schema_preserves_positional_inputs_and_defaults(self):
        schema = nodes.H3C_ContinuationModel.define_schema()
        ids = [inp.id for inp in schema.inputs]
        self.assertEqual(
            ids,
            [
                "model",
                "segment",
                "continuation_model",
                "seam_lora_strength",
                "seam_lora_scoped",
                "stg_scale",
                "stg_mode",
                "stg_blocks",
                "stg_start",
                "stg_end",
            ],
        )
        by_id = {inp.id: inp for inp in schema.inputs}
        self.assertAlmostEqual(by_id["stg_scale"].default, 0.0)
        self.assertEqual(by_id["stg_mode"].default, "context_contrast")
        self.assertEqual(tuple(by_id["stg_mode"].options), ("context_contrast", "temporal_skip", "hybrid"))
        self.assertEqual(by_id["stg_blocks"].default, "28")
        self.assertAlmostEqual(by_id["stg_start"].default, 0.10)
        self.assertAlmostEqual(by_id["stg_end"].default, 0.38)
        for opt_name in ("continuation_model", "stg_scale", "stg_mode", "stg_blocks", "stg_start", "stg_end"):
            self.assertTrue(by_id[opt_name].optional, opt_name)

    def test_stg_scale_zero_is_exact_identity_with_zero_extra_forward_passes(self):
        patcher, dit = _make_mock_patcher(num_layers=4)
        cont_patcher, cont_dit = _make_mock_patcher(num_layers=4)
        seg_cont = _plan(39, 124)
        seg_fresh = _plan(0, 124)

        out_fresh = nodes.H3C_ContinuationModel.execute(
            patcher, seg_fresh, continuation_model=cont_patcher, stg_scale=0.0
        ).args[0]
        self.assertIs(out_fresh, patcher)
        self.assertIsNone(continuity_stg.get_stg_state(out_fresh))
        self.assertNotIn("model_function_wrapper", patcher.model_options)

        out_cont = nodes.H3C_ContinuationModel.execute(
            patcher, seg_cont, continuation_model=cont_patcher, stg_scale=0.0
        ).args[0]
        self.assertIs(out_cont, cont_patcher)
        self.assertIsNone(continuity_stg.get_stg_state(out_cont))
        self.assertNotIn("model_function_wrapper", cont_patcher.model_options)

        # Simulate an 8-step schedule: stg_scale=0.0 runs exactly 8 passes (zero extra passes).
        sigmas = torch.linspace(1.0, 0.0, 9)
        x = torch.randn(1, 24, 37, 4, 4)
        for s in sigmas[:-1]:
            wrapper = out_cont.model_options.get("model_function_wrapper")
            if wrapper is not None:
                wrapper(out_cont.model.apply_model, {"input": x, "timestep": s.view(1), "c": {"transformer_options": {"sample_sigmas": sigmas}}})
            else:
                out_cont.model.apply_model(x, s.view(1), transformer_options={"sample_sigmas": sigmas})
        self.assertEqual(cont_dit.forward_calls, 8)
        self.assertEqual(dit.forward_calls, 0)

    def test_parameter_validation_and_fresh_clip_context_contrast_passthrough(self):
        patcher, _ = _make_mock_patcher(num_layers=4)
        seg = _plan(39, 124)

        for bad_scale in (-0.05, float("nan"), float("inf")):
            with self.assertRaisesRegex(ValueError, "stg_scale"):
                nodes.H3C_ContinuationModel.execute(patcher, seg, stg_scale=bad_scale, stg_blocks="2")

        with self.assertRaisesRegex(ValueError, "stg_mode"):
            nodes.H3C_ContinuationModel.execute(patcher, seg, stg_scale=0.8, stg_mode="invalid", stg_blocks="2")

        for bad_blocks in ("", "abc", "-1", "1-2-3"):
            with self.assertRaisesRegex(ValueError, "stg_blocks"):
                nodes.H3C_ContinuationModel.execute(patcher, seg, stg_scale=0.8, stg_blocks=bad_blocks)

        # Block 28 is out of range for a 4-layer model (valid 0..3)
        with self.assertRaisesRegex(ValueError, "stg_blocks"):
            nodes.H3C_ContinuationModel.execute(patcher, seg, stg_scale=0.8, stg_blocks="28")

        for s_start, s_end in ((-0.1, 0.4), (0.1, 1.2), (0.5, 0.2), (float("nan"), 0.4)):
            with self.assertRaisesRegex(ValueError, "stg_start|stg_end"):
                nodes.H3C_ContinuationModel.execute(
                    patcher, seg, stg_scale=0.8, stg_blocks="2", stg_start=s_start, stg_end=s_end
                )

        # Fresh/cut clip (ctx_tok == 0) in context_contrast mode passes through untouched (0 wasted passes).
        seg_fresh = _plan(0, 124)
        fresh_model = nodes.H3C_ContinuationModel.execute(
            patcher, seg_fresh, stg_scale=1.0, stg_mode="context_contrast", stg_blocks="2"
        ).args[0]
        self.assertIs(fresh_model, patcher)

        # Audio-only patch and flatten runs also pass through untouched.
        seg_audio_only = copy.copy(seg)
        seg_audio_only.timeline = {"patch": "p1", "audio_only": True}
        self.assertIs(
            nodes.H3C_ContinuationModel.execute(patcher, seg_audio_only, stg_scale=1.0, stg_blocks="2").args[0],
            patcher,
        )


class ContinuityStgStepWindowAndImmutabilityTest(unittest.TestCase):
    def test_step_window_gating_runs_second_pass_only_inside_window(self):
        patcher, dit = _make_mock_patcher(num_layers=4)
        seg = _plan(39, 124)
        guided = nodes.H3C_ContinuationModel.execute(
            patcher,
            seg,
            stg_scale=0.85,
            stg_mode="context_contrast",
            stg_blocks="1, 2",
            stg_start=0.10,
            stg_end=0.38,
        ).args[0]

        # Base ModelPatcher is completely unmutated.
        self.assertIsNot(guided, patcher)
        self.assertNotIn("model_function_wrapper", patcher.model_options)
        self.assertEqual(patcher.model_options, {"transformer_options": {}})
        self.assertIsNone(continuity_stg.get_stg_state(patcher))

        state = continuity_stg.get_stg_state(guided)
        self.assertIsNotNone(state)
        wrapper = guided.model_options["model_function_wrapper"]

        # 8-step schedule: u = step_idx / 7 -> [0.0, 0.1429, 0.2857, 0.4286, 0.5714, 0.7143, 0.8571, 1.0]
        # Only steps 1 and 2 lie inside [0.10, 0.38] -> 2 passes on steps 1 & 2, 1 pass on the other 6 steps.
        sigmas = torch.linspace(1.0, 0.0, 9)
        x = torch.randn(1, 24, 37, 4, 4)
        per_step_calls = []
        for step_idx, s in enumerate(sigmas[:-1]):
            before = dit.forward_calls
            wrapper(
                guided.model.apply_model,
                {
                    "input": x,
                    "timestep": s.view(1),
                    "c": {"transformer_options": {"sample_sigmas": sigmas}},
                    "cond_or_uncond": [0],
                },
            )
            per_step_calls.append(dit.forward_calls - before)

        self.assertEqual(per_step_calls, [1, 2, 2, 1, 1, 1, 1, 1])
        self.assertEqual(dit.forward_calls, 10)
        self.assertEqual(state.clean_passes, 8)
        self.assertEqual(state.perturbed_passes, 2)
        self.assertEqual(state.skipped_window_passes, 6)
        # 2 active steps * 2 patched blocks (1, 2) = 4 perturbed block executions.
        self.assertEqual(state.perturbed_block_calls, 4)

    def test_sigma_fallback_window_and_nested_apply_model_anti_recursion(self):
        patcher, dit = _make_mock_patcher(num_layers=4)
        seg = _plan(39, 124)
        base_opts_snapshot = copy.deepcopy(patcher.model_options)

        guided = nodes.H3C_ContinuationModel.execute(
            patcher,
            seg,
            stg_scale=1.0,
            stg_mode="context_contrast",
            stg_blocks="2",
            stg_start=0.10,
            stg_end=0.38,
        ).args[0]

        # Re-wrapping an already-STG-patched model unwraps cleanly without 2x2=4 exponential passes.
        guided_repatched = continuity_stg.apply_continuity_stg(
            guided, seg, stg_scale=0.9, stg_mode="hybrid", stg_blocks="2", stg_start=0.10, stg_end=0.38
        )
        wrapper = guided_repatched.model_options["model_function_wrapper"]
        x = torch.randn(1, 24, 37, 4, 4)

        # Without sample_sigmas, u = 1 - sigma:
        # sigma=0.95 -> u=0.05 (outside -> 1 pass)
        # sigma=0.75 -> u=0.25 (inside  -> 2 passes)
        # sigma=0.40 -> u=0.60 (outside -> 1 pass)
        for sigma, expected_calls in ((0.95, 1), (0.75, 2), (0.40, 1)):
            before = dit.forward_calls
            wrapper(
                guided_repatched.model.apply_model,
                {"input": x, "timestep": torch.tensor([sigma]), "c": {}},
            )
            self.assertEqual(dit.forward_calls - before, expected_calls)

        # Anti-recursion check: if apply_model re-enters wrapper internally, it MUST NOT recurse infinitely.
        dit.forward_calls = 0

        def recursive_apply(xx, tt, **cc):
            return wrapper(
                guided_repatched.model.apply_model,
                {"input": xx, "timestep": tt, "c": cc},
            )

        out = wrapper(
            recursive_apply,
            {"input": x, "timestep": torch.tensor([0.75]), "c": {}},
        )
        self.assertEqual(tuple(out.shape), tuple(x.shape))
        self.assertEqual(dit.forward_calls, 2)  # Strictly 1 clean + 1 perturbed, zero infinite recursion!
        self.assertEqual(patcher.model_options, base_opts_snapshot)


class ContinuityStgModesVarianceAndCarryTest(unittest.TestCase):
    def test_modes_steer_predictably_cap_velocity_std_and_preserve_zero_carry_err(self):
        torch.manual_seed(2026)
        seg = _plan(39, 124, ending_tok=5)  # ctx_tok=12, total_tok=37, end_tok=5 -> generated 12..32
        ctx_tok = 12
        end_tok = 5
        total_tok = 37
        gen_end = total_tok - end_tok

        # Construct structured prefix pattern (left side +2.0, right side -2.0) vs unanchored pop-in bias.
        x = torch.randn(1, 24, total_tok, 4, 4) * 0.35
        prefix_pattern = torch.zeros(1, 24, 1, 4, 4)
        prefix_pattern[:, :, :, :, :2] = 2.0
        prefix_pattern[:, :, :, :, 2:] = -2.0
        x[:, :, :ctx_tok] = prefix_pattern.expand(1, 24, ctx_tok, 4, 4) + torch.randn(1, 24, ctx_tok, 4, 4) * 0.05

        denoise_mask = torch.ones(1, 1, total_tok, 4, 4)
        denoise_mask[:, :, :ctx_tok] = 0.0
        denoise_mask[:, :, gen_end:] = 0.0

        # Hallucination bias: orthogonal unanchored person popping into top row (:2, :) on channels 12..24
        pop_bias = torch.zeros(1, 24, total_tok, 4, 4)
        pop_bias[:, 12:, ctx_tok:gen_end, :2, :] = 6.5
        pop_bias[:, 12:, ctx_tok:gen_end, 2:, :] = -6.5

        results = {}
        veda_counts = {}
        for mode_name, scale in (
            ("clean", 0.0),
            ("context_contrast", 1.25),
            ("temporal_skip", 1.25),
            ("hybrid", 1.25),
        ):
            patcher, dit = _make_mock_patcher(num_layers=4, latent_t=total_tok, ctx_tok=ctx_tok, use_const_sampling=False)
            dit.hallucination_bias = pop_bias
            eff_mode = "context_contrast" if mode_name == "clean" else mode_name
            guided = nodes.H3C_ContinuationModel.execute(
                patcher,
                seg,
                stg_scale=scale,
                stg_mode=eff_mode,
                stg_blocks="1, 2",
                stg_start=0.10,
                stg_end=0.38,
            ).args[0]
            fn = guided.model_options.get("model_function_wrapper")
            args = {
                "input": x.clone(),
                "timestep": torch.tensor([0.75]),  # u = 0.25 inside [0.10, 0.38]
                "c": {"denoise_mask": denoise_mask},
                "cond_or_uncond": [0],
            }
            vel = fn(guided.model.apply_model, args) if fn else guided.model.apply_model(args["input"], args["timestep"], **args["c"])
            results[mode_name] = vel
            veda_counts[mode_name] = sum(b.attn.veda_calls for b in dit.blocks)

        v_clean = results["clean"]
        self.assertGreater(veda_counts["context_contrast"], veda_counts["clean"])

        # All three active modes produce distinct guided trajectories on generated tokens [ctx_tok:gen_end]
        for m in ("context_contrast", "temporal_skip", "hybrid"):
            v_m = results[m]
            self.assertFalse(torch.allclose(v_m[:, :, ctx_tok:gen_end], v_clean[:, :, ctx_tok:gen_end], atol=1e-4), m)
            # Zero guidance delta on frozen prefix (:ctx_tok) and frozen ending (gen_end:) -> carryErr == 0.0!
            self.assertEqual(float((v_m[:, :, :ctx_tok] - v_clean[:, :, :ctx_tok]).abs().max().item()), 0.0, m)
            self.assertEqual(float((v_m[:, :, gen_end:] - v_clean[:, :, gen_end:]).abs().max().item()), 0.0, m)
            self.assertTrue(bool((v_m[:, :, :ctx_tok] == 0.0).all()), m)
            self.assertTrue(bool((v_m[:, :, gen_end:] == 0.0).all()), m)

            # Variance-clamped velocity rescaling cap: std(v_stg) <= std(v_clean) globally, per-phase, and per-(phase, channel)!
            vc_gen = v_clean[:, :, ctx_tok:gen_end].float()
            vm_gen = v_m[:, :, ctx_tok:gen_end].float()
            self.assertLessEqual(vm_gen.std(unbiased=False).item(), vc_gen.std(unbiased=False).item() + 1e-6, m)
            p0 = [k for k in range(gen_end - ctx_tok) if (ctx_tok + k) % 5 == 0]
            p1 = [k for k in range(gen_end - ctx_tok) if (ctx_tok + k) % 5 != 0]
            for ph_idx in (p0, p1):
                self.assertLessEqual(
                    vm_gen[:, :, ph_idx].std(unbiased=False).item(),
                    vc_gen[:, :, ph_idx].std(unbiased=False).item() + 1e-6,
                    m,
                )
                std_pc_m = vm_gen[:, :, ph_idx].std(dim=(2, 3, 4), unbiased=False)
                std_pc_c = vc_gen[:, :, ph_idx].std(dim=(2, 3, 4), unbiased=False)
                self.assertTrue(bool((std_pc_m <= std_pc_c + 1e-6).all()), m)

        self.assertFalse(torch.allclose(results["context_contrast"], results["temporal_skip"], atol=1e-4))
        self.assertFalse(torch.allclose(results["hybrid"], results["context_contrast"], atol=1e-4))
        self.assertFalse(torch.allclose(results["hybrid"], results["temporal_skip"], atol=1e-4))

        # Directional continuity proof: context_contrast boosts alignment with prefix spatial layout (left > right)
        # and repels the right-side pop-in hallucination compared to unguided clean velocity!
        target_dir = prefix_pattern.expand(1, 24, gen_end - ctx_tok, 4, 4).flatten()
        clean_cos = torch.nn.functional.cosine_similarity(
            v_clean[:, :, ctx_tok:gen_end].flatten().unsqueeze(0), target_dir.unsqueeze(0)
        ).item()
        cc_cos = torch.nn.functional.cosine_similarity(
            results["context_contrast"][:, :, ctx_tok:gen_end].flatten().unsqueeze(0), target_dir.unsqueeze(0)
        ).item()
        self.assertGreater(cc_cos, clean_cos + 0.05)

        # Simulate Euler step x_next = x - dt * v: carried prefix tokens have exact carryErr == 0.0!
        x_next = x - 0.125 * results["context_contrast"]
        carry_err = float((x_next[:, :, :ctx_tok] - x[:, :, :ctx_tok]).abs().max().item())
        ending_err = float((x_next[:, :, gen_end:] - x[:, :, gen_end:]).abs().max().item())
        self.assertEqual(carry_err, 0.0)
        self.assertEqual(ending_err, 0.0)

    def test_fresh_temporal_skip_cfg_batch_chunk_patch_and_layoutless_mock(self):
        torch.manual_seed(314)
        # 1) Fresh clip (ctx_tok=0): temporal_skip and hybrid still steer generated tokens.
        seg_fresh = _plan(0, 124)
        patcher_fresh, dit_fresh = _make_mock_patcher(num_layers=3, latent_t=37, ctx_tok=0)
        guided_ts = nodes.H3C_ContinuationModel.execute(
            patcher_fresh, seg_fresh, stg_scale=1.0, stg_mode="temporal_skip", stg_blocks="1"
        ).args[0]
        x_fresh = torch.randn(1, 24, 37, 4, 4)
        v_clean_f = patcher_fresh.model.apply_model(x_fresh, torch.tensor([0.75]))
        v_ts_f = guided_ts.model_options["model_function_wrapper"](
            guided_ts.model.apply_model,
            {"input": x_fresh, "timestep": torch.tensor([0.75]), "c": {}},
        )
        self.assertEqual(dit_fresh.forward_calls, 3)  # 1 direct + 2 via STG wrapper
        self.assertFalse(torch.allclose(v_ts_f, v_clean_f, atol=1e-4))
        self.assertLessEqual(v_ts_f.std(unbiased=False).item(), v_clean_f.std(unbiased=False).item() + 1e-6)

        # 2) Chunk patch (context_frames=0, timeline={'patch': 'p1'}, carried_video shape [1, 24, 5, 4, 4])
        seg_patch = nodes.SegmentPlan(
            sequence=None,
            context_frames=0,
            carried_ticks=0,
            frames=124,
            latent_size=(4, 4),
            carried_video=torch.randn(1, 24, 5, 4, 4),
            carried_audio=None,
            timeline={"patch": "p1"},
        )
        ctx_tok, end_tok, total_tok, skip_vid = continuity_stg.resolve_segment_tokens(seg_patch)
        self.assertEqual((ctx_tok, end_tok, total_tok, skip_vid), (5, 0, 37, False))

        # 3) cond_or_uncond=[1] (uncond-only call) skips 2nd pass; [0, 1] guides only row 0.
        seg_cont = _plan(39, 124)
        guided_cc = nodes.H3C_ContinuationModel.execute(
            patcher_fresh, seg_cont, stg_scale=1.0, stg_mode="temporal_skip", stg_blocks="1"
        ).args[0]
        state_cc = continuity_stg.get_stg_state(guided_cc)
        fn_cc = guided_cc.model_options["model_function_wrapper"]
        fn_cc(
            lambda xx, tt, **cc: xx * 0.5,
            {"input": x_fresh, "timestep": torch.tensor([0.75]), "c": {}, "cond_or_uncond": [1]},
        )
        self.assertEqual(state_cc.perturbed_passes, 0)
        self.assertEqual(state_cc.skipped_window_passes, 1)

        x_pair = torch.cat([x_fresh, x_fresh * 0.7], dim=0)
        call_n = [0]

        def synth_pair_apply(xx, tt, **cc):
            call_n[0] += 1
            return xx if call_n[0] == 1 else torch.flip(xx, dims=[-1])

        mixed_out = fn_cc(
            synth_pair_apply,
            {"input": x_pair, "timestep": torch.tensor([0.75, 0.75]), "c": {}, "cond_or_uncond": [0, 1]},
        )
        # Uncond row 1 stays identical to clean pass (x_pair[1] * 1.0), while cond row 0 is guided on [12:] and untouched on [:12]
        self.assertTrue(torch.equal(mixed_out[1], x_pair[1]))
        self.assertTrue(torch.equal(mixed_out[0, :, :12], x_pair[0, :, :12]))
        self.assertFalse(torch.allclose(mixed_out[0, :, 12:], x_pair[0, :, 12:]))

        # 4) Layout-less minimal mock DiT fallback (resolves video span via expected_total_tok)
        span = continuity_stg._resolve_video_token_span(torch.zeros(37 * 4, 32), None, expected_total_tok=37)
        self.assertEqual(span, (0, 148, 37, 4))

    def test_const_denoised_space_and_bfloat16_rescaling_invariants(self):
        torch.manual_seed(99)
        seg = _plan(39, 124)
        ctx_tok = 12
        total_tok = 37
        x = torch.randn(1, 24, total_tok, 4, 4)
        carried_orig = x[:, :, :ctx_tok].clone()
        mask = torch.ones(1, 1, total_tok, 4, 4)
        mask[:, :, :ctx_tok] = 0.0

        patcher, _ = _make_mock_patcher(num_layers=4, latent_t=total_tok, ctx_tok=ctx_tok, use_const_sampling=True)
        guided = nodes.H3C_ContinuationModel.execute(
            patcher, seg, stg_scale=2.5, stg_mode="hybrid", stg_blocks="2", stg_start=0.10, stg_end=0.38
        ).args[0]

        sigma = torch.tensor([0.80])
        x0_clean = patcher.model.apply_model(x.clone(), sigma, denoise_mask=mask)
        x0_stg = guided.model_options["model_function_wrapper"](
            guided.model.apply_model,
            {"input": x.clone(), "timestep": sigma, "c": {"denoise_mask": mask}},
        )
        # Carried prefix in x0 space equals carried_orig bit-identically (carryErr == 0.0)
        self.assertTrue(torch.equal(x0_stg[:, :, :ctx_tok], carried_orig))
        self.assertFalse(torch.allclose(x0_stg[:, :, ctx_tok:], x0_clean[:, :, ctx_tok:], atol=1e-4))

        v_clean = (x - x0_clean) / 0.80
        v_stg = (x - x0_stg) / 0.80
        self.assertLessEqual(
            v_stg[:, :, ctx_tok:].std(unbiased=False).item(),
            v_clean[:, :, ctx_tok:].std(unbiased=False).item() + 1e-6,
        )

        # Direct bfloat16 rescaling cap check
        vc_bf16 = (torch.randn(1, 24, 25, 4, 4) * 0.6).to(torch.bfloat16)
        vp_bf16 = (torch.randn(1, 24, 25, 4, 4) * 1.4).to(torch.bfloat16)
        vstg_bf16 = continuity_stg.combine_guided_velocity(vc_bf16, vp_bf16, 3.0, ctx_tok=12)
        self.assertEqual(vstg_bf16.dtype, torch.bfloat16)
        self.assertTrue(torch.equal(vstg_bf16[:, :, :12], vc_bf16[:, :, :12]))
        self.assertLessEqual(
            vstg_bf16[:, :, 12:].float().std(unbiased=False).item(),
            vc_bf16[:, :, 12:].float().std(unbiased=False).item() + 1e-5,
        )

    def test_nested_and_packed_av_denoise_masks_preserve_frozen_spatial_and_interior_frames(self):
        torch.manual_seed(404)
        ctx_tok = 12
        end_tok = 5
        total_tok = 37
        gen_end = total_tok - end_tok
        seg = _plan(39, 124, ending_tok=end_tok)

        vid_in = torch.randn(1, 24, total_tok, 4, 4)
        aud_in = torch.randn(1, 32, 2, 12)
        shapes = [tuple(vid_in.shape), tuple(aud_in.shape)]

        # Freeze prefix, ending, interior frames 18:20, and top spatial half (:2, :) on generated frames.
        vid_mask_1ch = torch.ones(1, 1, total_tok, 4, 4)
        vid_mask_1ch[:, :, :ctx_tok] = 0.0
        vid_mask_1ch[:, :, gen_end:] = 0.0
        vid_mask_1ch[:, :, 18:20] = 0.0
        vid_mask_1ch[:, :, ctx_tok:gen_end, :2, :] = 0.0
        aud_mask_1ch = torch.ones(1, 1, 2, 12)

        vid_mask_full = vid_mask_1ch.expand_as(vid_in).contiguous()
        aud_mask_full = aud_mask_1ch.expand_as(aud_in).contiguous()

        # Non-zero, distinct clean vs perturbed velocities everywhere (including frozen positions),
        # matching real MiniMax H3 where denoise_mask modulates timesteps rather than zeroing velocity.
        v_clean_base = torch.randn_like(vid_in) * 0.8 + 0.25
        v_pert_base = torch.randn_like(vid_in) * 0.8 - 0.35
        a_clean_base = torch.randn_like(aud_in) * 0.5
        a_pert_base = torch.randn_like(aud_in) * 0.5

        sigma = torch.tensor([0.75])  # u = 0.25 inside [0.10, 0.38]

        for pack_kind in ("nested", "packed"):
            for use_const in (False, True):
                patcher, _ = _make_mock_patcher(
                    num_layers=4,
                    latent_t=total_tok,
                    ctx_tok=ctx_tok,
                    use_const_sampling=use_const,
                )
                guided = nodes.H3C_ContinuationModel.execute(
                    patcher,
                    seg,
                    stg_scale=1.5,
                    stg_mode="context_contrast",
                    stg_blocks="1",
                    stg_start=0.10,
                    stg_end=0.38,
                ).args[0]
                fn = guided.model_options["model_function_wrapper"]

                if pack_kind == "nested":
                    x_av = NestedTensor((vid_in.clone(), aud_in.clone()))
                    mask_av = NestedTensor((vid_mask_1ch.clone(), aud_mask_1ch.clone()))
                    c_extra = {}
                else:
                    x_av, packed_shapes = comfy.utils.pack_latents((vid_in.clone(), aud_in.clone()))
                    mask_av, _ = comfy.utils.pack_latents((vid_mask_full.clone(), aud_mask_full.clone()))
                    c_extra = {"latent_shapes": packed_shapes}

                call_idx = [0]

                def av_apply(xx, tt, **cc):
                    call_idx[0] += 1
                    is_pert = call_idx[0] > 1
                    v_vel = v_pert_base if is_pert else v_clean_base
                    a_vel = a_pert_base if is_pert else a_clean_base
                    if pack_kind == "nested":
                        if use_const:
                            v_out = vid_in - float(tt.item()) * v_vel
                            a_out = aud_in - float(tt.item()) * a_vel
                            return NestedTensor((v_out, a_out))
                        return NestedTensor((v_vel.clone(), a_vel.clone()))
                    packed_vel = comfy.utils.pack_latents((v_vel, a_vel))[0]
                    if use_const:
                        return patcher.model.model_sampling.calculate_denoised(tt, packed_vel.float(), xx)
                    return packed_vel

                out_av = fn(
                    av_apply,
                    {
                        "input": x_av,
                        "timestep": sigma,
                        "c": {"denoise_mask": mask_av, **c_extra},
                        "cond_or_uncond": [0],
                    },
                )
                self.assertEqual(call_idx[0], 2, (pack_kind, use_const))

                if pack_kind == "nested":
                    self.assertTrue(getattr(out_av, "is_nested", False))
                    out_v, out_a = out_av.tensors
                else:
                    out_v, out_a = comfy.utils.unpack_latents(out_av, shapes)

                expected_v_clean = (vid_in - float(sigma.item()) * v_clean_base) if use_const else v_clean_base
                expected_a_clean = (aud_in - float(sigma.item()) * a_clean_base) if use_const else a_clean_base

                # Audio stream and leading/trailing context are untouched.
                self.assertTrue(torch.allclose(out_a, expected_a_clean, atol=1e-6), (pack_kind, use_const))
                self.assertTrue(torch.equal(out_v[:, :, :ctx_tok], expected_v_clean[:, :, :ctx_tok]), (pack_kind, use_const))
                self.assertTrue(torch.equal(out_v[:, :, gen_end:], expected_v_clean[:, :, gen_end:]), (pack_kind, use_const))

                # Frozen interior frames (18:20) and frozen spatial region (:2, :) preserve clean output.
                atol = 1e-5 if use_const else 0.0
                self.assertTrue(
                    torch.allclose(out_v[:, :, 18:20], expected_v_clean[:, :, 18:20], atol=atol),
                    (pack_kind, use_const),
                )
                self.assertTrue(
                    torch.allclose(
                        out_v[:, :, ctx_tok:gen_end, :2, :],
                        expected_v_clean[:, :, ctx_tok:gen_end, :2, :],
                        atol=atol,
                    ),
                    (pack_kind, use_const),
                )

                # Unfrozen generated region on unfrozen frames is actively guided.
                self.assertFalse(
                    torch.allclose(out_v[:, :, 12:18, 2:, :], expected_v_clean[:, :, 12:18, 2:, :], atol=1e-4),
                    (pack_kind, use_const),
                )

    def test_unpack_video_denoise_mask_edge_cases_and_safe_fallback(self):
        torch.manual_seed(505)
        ctx_tok = 12
        total_tok = 37
        seg = _plan(39, 124)

        vid = torch.randn(1, 24, total_tok, 4, 4)
        aud = torch.randn(1, 32, 2, 12)
        shapes = [tuple(vid.shape), tuple(aud.shape)]

        # 1) Direct helper edge cases: None, plain 5D, empty NestedTensor, non-5D nested stream, mismatched packed mask.
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(None, shapes))
        plain_5d = torch.ones(1, 1, total_tok, 4, 4)
        self.assertIs(continuity_stg._unpack_video_denoise_mask(plain_5d, shapes), plain_5d)

        empty_nested = types.SimpleNamespace(is_nested=True, tensors=())
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(empty_nested, shapes))

        non_5d_nested = NestedTensor((torch.ones(1, 1, 2, 12),))
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(non_5d_nested, shapes))

        # Packed mask built from 1-channel masks does not match 24/32-channel latent `shapes`.
        mismatched_packed, _ = comfy.utils.pack_latents(
            (torch.ones(1, 1, total_tok, 4, 4), torch.ones(1, 1, 2, 12))
        )
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(mismatched_packed, shapes))

        # Over-long packed mask (e.g. total_tok + 1 frames) must return None rather than silently misaligning channels.
        overlong_vid_mask = torch.zeros(1, 24, total_tok + 1, 4, 4)
        overlong_packed, _ = comfy.utils.pack_latents((overlong_vid_mask, torch.ones(1, 32, 2, 12)))
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(overlong_packed, shapes))

        # Non-3D packed mask, 3D mask with shape[1] != 1, and malformed/short `shapes` must also return None.
        valid_packed, _ = comfy.utils.pack_latents((torch.ones_like(vid), torch.ones_like(aud)))
        non_3d_packed = valid_packed.unsqueeze(-1)
        bad_ch_packed = torch.ones(1, 2, valid_packed.shape[2])
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(non_3d_packed, shapes))
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(bad_ch_packed, shapes))
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(valid_packed, None))
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(valid_packed, shapes[:1]))
        self.assertIsNone(continuity_stg._unpack_video_denoise_mask(valid_packed, [(1, "bad"), (1, 2)]))

        # 2) End-to-end stg_unet_wrapper falls back cleanly instead of crashing on empty or mismatched masks.
        patcher, _ = _make_mock_patcher(num_layers=4, latent_t=total_tok, ctx_tok=ctx_tok, use_const_sampling=False)
        guided = nodes.H3C_ContinuationModel.execute(
            patcher,
            seg,
            stg_scale=1.0,
            stg_mode="context_contrast",
            stg_blocks="1",
            stg_start=0.10,
            stg_end=0.38,
        ).args[0]
        fn = guided.model_options["model_function_wrapper"]

        packed_x, packed_shapes = comfy.utils.pack_latents((vid, aud))
        v_c = torch.randn_like(vid)
        v_p = torch.randn_like(vid)
        a_c = torch.randn_like(aud)

        for bad_mask in (None, empty_nested, mismatched_packed, overlong_packed, non_3d_packed):
            calls = [0]

            def packed_apply(xx, tt, **cc):
                calls[0] += 1
                return comfy.utils.pack_latents((v_p if calls[0] > 1 else v_c, a_c))[0]

            out = fn(
                packed_apply,
                {
                    "input": packed_x,
                    "timestep": torch.tensor([0.75]),
                    "c": {"denoise_mask": bad_mask, "latent_shapes": packed_shapes},
                    "cond_or_uncond": [0],
                },
            )
            out_v, out_a = comfy.utils.unpack_latents(out, packed_shapes)
            self.assertEqual(calls[0], 2)
            self.assertTrue(torch.equal(out_a, a_c))
            self.assertTrue(torch.equal(out_v[:, :, :ctx_tok], v_c[:, :, :ctx_tok]))
            self.assertFalse(torch.allclose(out_v[:, :, ctx_tok:], v_c[:, :, ctx_tok:], atol=1e-4))


class RealMiniMaxH3AndProtectionCompositionTest(unittest.TestCase):
    def test_composes_cleanly_upstream_of_continuity_protection_on_real_tiny_minimax_h3(self):
        torch.manual_seed(515)
        latent, segment, front = carried(ending=True)
        prepared, originals = protection.prepare_latent(latent, segment, front)

        core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
        torch.nn.Module.__init__(core)
        core.diffusion_model = tiny_model()  # real MiniMaxH3Model with 3 DiTBlocks (0, 1, 2)
        core.latent_format = comfy.latent_formats.MiniMaxH3AV()
        core.model_sampling = types.SimpleNamespace(
            audio_scale=3.0,
            calculate_denoised=_ConstSampling().calculate_denoised,
        )
        core.latent_shapes = None
        base = comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))

        # 1) Wire H3C_ContinuationModel with STG on block 1
        stg_model = nodes.H3C_ContinuationModel.execute(
            base,
            segment,
            stg_scale=0.80,
            stg_mode="context_contrast",
            stg_blocks="1",
            stg_start=0.10,
            stg_end=0.60,
        ).args[0]
        stg_state = continuity_stg.get_stg_state(stg_model)
        self.assertIsNotNone(stg_state)

        # 2) Wire H3C_ContinuityProtection downstream (also patching block 1 with FeatureGuard!)
        with mock.patch.object(protection, "_current_source"):
            prot_model, receipt = protection.patch_model(
                stg_model,
                prepared,
                segment,
                originals,
                None,
                dict(method=protection.METHOD, source_stamp=[1, 2]),
                feature_guard=0.55,
                feature_guard_blocks=(1,),
            )

        # Base model remains completely untouched by both nodes!
        self.assertNotIn("model_function_wrapper", base.model_options)
        self.assertEqual(base.model_options, {"transformer_options": {}})
        self.assertEqual(base.wrappers, {})

        dm = core.diffusion_model
        text = torch.randn(1, 5, 64)
        sigmas = torch.tensor([1.0, 0.65, 0.30, 0.0])  # 3 steps: u = [0.0, 0.5, 1.0]; step 1 (u=0.5) inside [0.10, 0.60]

        def custom_predict(xx, tt, **c):
            v, a = comfy.utils.unpack_latents(xx, c["latent_shapes"])
            topts = dict(prot_model.model_options.get("transformer_options") or {})
            c_topts = c.get("transformer_options") or {}
            # Merge keeping per-call STG flags in c_topts
            merged_topts = dict(topts, **c_topts)
            if "patches_replace" in topts:
                merged_topts["patches_replace"] = topts["patches_replace"]
            audio_m = torch.ones((1, 1, 2, a.shape[-1]), dtype=torch.float32)
            out_v, out_a = dm.forward(
                [v, a],
                tt * 1000.0,
                text,
                transformer_options=merged_topts,
                denoise_mask=c.get("denoise_mask"),
                audio_denoise_mask=audio_m,
            )
            packed_vel = comfy.utils.pack_latents((out_v, out_a))[0]
            return core.model_sampling.calculate_denoised(tt, packed_vel.float(), xx)

        guider = CpuGuider(prot_model)
        guider.set_cfg(1.0)
        guider.custom_predict = custom_predict
        noise = types.SimpleNamespace(
            seed=7,
            generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat["samples"].tensors]),
        )

        with mock.patch.object(protection, "_current_source"), \
                mock.patch("latent_preview.prepare_callback", side_effect=lambda m, st, out: None):
            outputs = SamplerCustomAdvanced.execute(noise, guider, object(), sigmas, prepared).args

        self.assertTrue(receipt.complete)
        self.assertGreater(receipt.feature_guard_calls, 0)
        self.assertGreater(stg_state.perturbed_passes, 0)
        self.assertGreater(stg_state.perturbed_block_calls, 0)
        self.assertGreater(stg_state.skipped_window_passes, 0)

        # Bit-exact carried prefix (:12) and frozen ending (-7:) preserved across both outputs (carryErr == 0.0)!
        for out in outputs:
            self.assertTrue(torch.equal(out["samples"].tensors[0][:, :, :12], originals))
            self.assertTrue(torch.equal(out["samples"].tensors[0][:, :, -7:], segment.ending_video))

    def test_real_tiny_minimax_h3_inplace_mod_gate_all_modes_and_flat_prefix_invariance(self):
        """Regression for in-place DiTBlock._mod_gate mutation on real MiniMaxH3Model across all STG modes."""
        torch.manual_seed(808)
        dm = tiny_model()  # real MiniMaxH3Model (num_layers=3: blocks 0, 1, 2)

        class _RealTinyCore(nn.Module):
            def __init__(self, diffusion_model):
                super().__init__()
                self.diffusion_model = diffusion_model
                self.latent_shapes = None
                self.model_sampling = types.SimpleNamespace(audio_scale=1.0)
                self.text = torch.randn(1, 5, 64)
                self.audio = torch.randn(1, 32, 2, 12)

            def apply_model(self, video_x, timestep, **c):
                topts = dict(c.get("transformer_options") or {})
                audio_m = torch.ones((1, 1, 2, self.audio.shape[-1]), dtype=torch.float32)
                out_v, _ = self.diffusion_model.forward(
                    [video_x.clone(), self.audio.clone()],
                    timestep * 1000.0,
                    self.text,
                    transformer_options=topts,
                    denoise_mask=c.get("denoise_mask"),
                    audio_denoise_mask=audio_m,
                )
                return out_v

        core = _RealTinyCore(dm)
        base = comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))

        # 56f clip (17*3 + 5) -> 17 latent video tokens; 22f carry -> 7 prefix tokens
        seg_cont = _plan(22, 56, latent_size=(4, 6))
        ctx_tok = 7
        total_tok = 17
        video_x = torch.randn(1, 24, total_tok, 4, 6)
        mask_cont = torch.ones(1, 1, total_tok, 4, 6)
        mask_cont[:, :, :ctx_tok] = 0.0
        sigma = torch.tensor([0.75])  # u = 0.25 inside [0.10, 0.38]

        with torch.no_grad():
            v_clean = core.apply_model(video_x, sigma, denoise_mask=mask_cont)

            # 1) All 3 modes on continuing clip produce non-zero guidance delta on real in-place MiniMaxH3Model!
            mode_outputs = {}
            for mode in ("context_contrast", "temporal_skip", "hybrid"):
                guided = nodes.H3C_ContinuationModel.execute(
                    base,
                    seg_cont,
                    stg_scale=1.2,
                    stg_mode=mode,
                    stg_blocks="1",
                    stg_start=0.10,
                    stg_end=0.38,
                ).args[0]
                fn = guided.model_options["model_function_wrapper"]
                v_stg = fn(
                    guided.model.apply_model,
                    {"input": video_x, "timestep": sigma, "c": {"denoise_mask": mask_cont}},
                )
                mode_outputs[mode] = v_stg
                max_diff = float((v_stg[:, :, ctx_tok:] - v_clean[:, :, ctx_tok:]).abs().max().item())
                self.assertGreater(max_diff, 1e-4, f"Real MiniMaxH3Model {mode} must not be a no-op!")
                self.assertEqual(float((v_stg[:, :, :ctx_tok] - v_clean[:, :, :ctx_tok]).abs().max().item()), 0.0, mode)
                self.assertLessEqual(
                    v_stg[:, :, ctx_tok:].std(unbiased=False).item(),
                    v_clean[:, :, ctx_tok:].std(unbiased=False).item() + 1e-6,
                    mode,
                )

            self.assertFalse(torch.allclose(mode_outputs["context_contrast"], mode_outputs["temporal_skip"], atol=1e-4))
            self.assertFalse(torch.allclose(mode_outputs["hybrid"], mode_outputs["context_contrast"], atol=1e-4))
            self.assertFalse(torch.allclose(mode_outputs["hybrid"], mode_outputs["temporal_skip"], atol=1e-4))

            # 2) Fresh/cut clip (ctx_tok == 0): both temporal_skip AND hybrid produce non-zero guidance on real MiniMaxH3Model!
            seg_fresh = _plan(0, 56, latent_size=(4, 6))
            v_clean_fresh = core.apply_model(video_x, sigma)
            for fresh_mode in ("temporal_skip", "hybrid"):
                guided_fresh = nodes.H3C_ContinuationModel.execute(
                    base,
                    seg_fresh,
                    stg_scale=1.2,
                    stg_mode=fresh_mode,
                    stg_blocks="1",
                    stg_start=0.10,
                    stg_end=0.38,
                ).args[0]
                v_stg_fresh = guided_fresh.model_options["model_function_wrapper"](
                    guided_fresh.model.apply_model,
                    {"input": video_x, "timestep": sigma, "c": {}},
                )
                fresh_diff = float((v_stg_fresh - v_clean_fresh).abs().max().item())
                self.assertGreater(fresh_diff, 1e-4, f"Fresh ctx_tok=0 {fresh_mode} must not be a no-op!")
                self.assertLessEqual(
                    v_stg_fresh.std(unbiased=False).item(),
                    v_clean_fresh.std(unbiased=False).item() + 1e-6,
                    fresh_mode,
                )

            # 3) Flat-prefix invariance in context_contrast: when prefix hidden tokens entering block 1
            # already equal their spatiotemporal mean, context_contrast produces exact v_stg == v_clean!
            pre_flatten_base = base.clone()

            def flatten_prefix_after_block0(b_args, extra_args):
                res0 = extra_args["original_block"](b_args)
                h0 = res0["img"].clone()
                layout = b_args["layout"]
                va, _, _ = next(s for s in layout.segments if s[2] == "video")
                ft = (4 // 2) * (6 // 2)
                s0, s1 = va, va + ctx_tok * ft
                h0[s0:s1] = h0[s0:s1].float().mean(dim=0, keepdim=True).to(h0.dtype)
                return dict(res0, img=h0)

            pre_flatten_base.set_model_patch_replace(flatten_prefix_after_block0, "dit", "double_block", 0)
            v_flat_clean = core.apply_model(
                video_x,
                sigma,
                denoise_mask=mask_cont,
                transformer_options=pre_flatten_base.model_options["transformer_options"],
            )
            guided_flat = nodes.H3C_ContinuationModel.execute(
                pre_flatten_base,
                seg_cont,
                stg_scale=1.5,
                stg_mode="context_contrast",
                stg_blocks="1",
                stg_start=0.10,
                stg_end=0.38,
            ).args[0]
            v_flat_stg = guided_flat.model_options["model_function_wrapper"](
                guided_flat.model.apply_model,
                {
                    "input": video_x,
                    "timestep": sigma,
                    "c": {
                        "denoise_mask": mask_cont,
                        "transformer_options": guided_flat.model_options["transformer_options"],
                    },
                },
            )
            self.assertTrue(torch.equal(v_flat_stg, v_flat_clean))

    def test_stg_pauses_malloc_graph_isolates_sparse_uuids_and_avoids_full_fp32_clones(self):
        """Regression for RTX 5090 DynamicVRAM crash: STG must pause aimdo malloc_graph,
        isolate perturbed BlockSparseAttention UUIDs, and avoid 9x BF16/FP32 full-sequence clones."""
        torch.manual_seed(2027)
        seg_cont = _plan(22, 56, latent_size=(4, 4))
        patcher, _ = _make_mock_patcher(num_layers=4, latent_t=17, ctx_tok=7, use_const_sampling=False)

        pause_entries = [0]

        class _PauseSpy:
            def __enter__(self):
                pause_entries[0] += 1
                return self

            def __exit__(self, *args):
                return False

        seen_uuids: list[tuple] = []
        seen_perturbed: list[bool] = []

        def spy_apply(xx, tt, **c):
            topts = c.get("transformer_options") or {}
            seen_uuids.append(tuple(topts.get("uuids") or ()))
            seen_perturbed.append(continuity_stg._H3C_STG_PERTURBED_KEY in topts)
            return patcher.model.apply_model(xx, tt, **c)

        for mode in ("context_contrast", "temporal_skip", "hybrid"):
            guided = nodes.H3C_ContinuationModel.execute(
                patcher,
                seg_cont,
                stg_scale=0.8,
                stg_mode=mode,
                stg_blocks="1",
                stg_start=0.10,
                stg_end=0.38,
            ).args[0]
            fn = guided.model_options["model_function_wrapper"]
            seen_uuids.clear()
            seen_perturbed.clear()
            pause_entries[0] = 0
            x_bf16 = torch.randn(1, 24, 17, 4, 4, dtype=torch.bfloat16)
            base_uuid = "base-cond-uuid"
            with mock.patch("comfy.model_prefetch.pause_malloc_graph", side_effect=_PauseSpy):
                out = fn(
                    spy_apply,
                    {
                        "input": x_bf16,
                        "timestep": torch.tensor([0.75]),
                        "c": {"transformer_options": {"uuids": [base_uuid]}},
                    },
                )
            self.assertEqual(out.dtype, torch.bfloat16)
            self.assertGreater(pause_entries[0], 0, f"{mode} must pause comfy.model_prefetch malloc_graph!")
            self.assertEqual(seen_perturbed, [False, True])
            self.assertEqual(len(seen_uuids), 2)
            self.assertEqual(seen_uuids[0], (base_uuid,))
            self.assertNotEqual(
                seen_uuids[1],
                seen_uuids[0],
                f"{mode} perturbed pass must not share clean_args BlockSparseAttention uuids!",
            )


if __name__ == "__main__":
    unittest.main()
