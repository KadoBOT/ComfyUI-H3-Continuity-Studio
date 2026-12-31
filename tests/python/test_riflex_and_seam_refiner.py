"""Mathematical, tensor, and ComfyUI integration unit tests for RIFLEx RoPE extrapolation
(`h3_continuity/riflex.py`) and Surgical Seam-Straddling Micro-Refiner (`h3_continuity/seam_refiner.py`)."""

from __future__ import annotations

import json
import math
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
import comfy.nested_tensor
import comfy.patcher_extension as pe

from h3_continuity import latents, long_merge, riflex, seam_refiner, store, timeline, timing, windows


class _FakeMiniMaxH3DiffusionModel(torch.nn.Module):
    """Minimal faithful replica of `comfy.ldm.minimax.model.MiniMaxH3Model` RoPE + wrapper execution."""

    def __init__(self, inv_freq: torch.Tensor | None = None):
        super().__init__()
        self.patch_size = (1, 2, 2)
        self.rope = torch.nn.Module()
        base_inv = riflex.default_h3_inv_freq(16) if inv_freq is None else inv_freq.clone()
        self.rope.register_buffer("inv_freq", base_inv)
        self.last_angles: torch.Tensor | None = None
        self.last_rotation_table: torch.Tensor | None = None
        self.fail_inside_forward = False

    def rope_freqs(self, position_ids: torch.Tensor, device: torch.device) -> torch.Tensor:
        pos = position_ids.to(torch.float32).to(device)
        inv = self.rope.inv_freq.to(device=device, dtype=torch.float32)
        per_axis = pos.unsqueeze(-1) * inv.view(1, 1, -1)
        t_f, h_f, w_f = per_axis.unbind(dim=1)
        half = torch.cat((t_f, h_f, w_f), dim=-1)
        return torch.cat((half, half), dim=-1)

    def _build_positions(self, video_t: int) -> torch.Tensor:
        spans = torch.tensor(
            [riflex.H3_FRAME_RESCALE * timing.FRAME_PER_TOKEN[k % 5] for k in range(video_t)],
            dtype=torch.float64,
        )
        t_grid = 16.0 + torch.cat([torch.zeros(1, dtype=torch.float64), spans[:-1].cumsum(0)])
        pos = torch.zeros((video_t, 3), dtype=torch.float64)
        pos[:, 0] = t_grid
        pos[:, 1] = torch.linspace(-8.0, 8.0, steps=video_t, dtype=torch.float64)
        pos[:, 2] = torch.linspace(-12.0, 12.0, steps=video_t, dtype=torch.float64)
        return pos

    def _forward(self, x, timestep, context, transformer_options=None, **kwargs):
        if self.fail_inside_forward:
            raise RuntimeError("simulated forward error")
        video_x, audio_x = x[0], x[1]
        pos = self._build_positions(int(video_x.shape[2]))
        angles = self.rope_freqs(pos, video_x.device)
        self.last_angles = angles.detach().clone()
        half = angles.shape[-1] // 2
        ang = angles[:, :half]
        c, s = torch.cos(ang), torch.sin(ang)
        self.last_rotation_table = (
            torch.stack((c, -s, s, c), dim=-1).reshape(1, angles.shape[0], 1, half, 2, 2).to(video_x.dtype)
        )
        return [video_x.clone(), audio_x.clone()]

    def forward(self, x, timestep, context, transformer_options=None, **kwargs):
        topts = {} if transformer_options is None else transformer_options
        wrappers = pe.get_all_wrappers(pe.WrappersMP.DIFFUSION_MODEL, topts)
        return pe.WrapperExecutor.new_class_executor(self._forward, self, wrappers).execute(
            x, timestep, context, topts, **kwargs
        )


def _make_patcher(inv_freq: torch.Tensor | None = None):
    core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
    torch.nn.Module.__init__(core)
    core.diffusion_model = _FakeMiniMaxH3DiffusionModel(inv_freq=inv_freq)
    core.latent_format = comfy.latent_formats.MiniMaxH3AV()
    core.model_sampling = types.SimpleNamespace(audio_scale=1.0)
    core.latent_shapes = None
    return comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))


def _make_av_segment(frames: int, *, fill_base: float = 0.0, dtype: torch.dtype = torch.float32):
    t_tok = timing.tokens_for_frames(frames)
    t_aud = timing.ticks_for_frames(frames)
    t_ramp = torch.arange(t_tok, dtype=torch.float32).view(1, 1, t_tok, 1, 1)
    video = (fill_base + 0.1 * t_ramp).expand(1, 24, t_tok, 4, 4).to(dtype=dtype).clone()
    a_ramp = torch.arange(t_aud, dtype=torch.float32).view(1, 1, 1, t_aud)
    audio = (fill_base + 0.05 * a_ramp).expand(1, 32, 2, t_aud).to(dtype=dtype).clone()
    return video, audio


class RiflexMathAndPatcherTests(unittest.TestCase):
    def test_intrinsic_frequency_selection_matches_h3_362f_horizon(self):
        inv = riflex.default_h3_inv_freq(16, base=10000.0)
        train_span = riflex.h3_rope_span_for_frames(362)  # 362 * 5/3 = 603.333...
        k_star = riflex.identify_intrinsic_frequency(inv, train_span)
        # N_8 = 2*pi / 10000^(-8/16) = 2*pi * 100 = 628.3185 (closest to 603.333)
        self.assertEqual(k_star, 8)

        # Verify against brute-force analytical argmin across custom non-uniform tables
        custom_inv = torch.tensor([1.0, 0.25, 2.0 * math.pi / 195.0, 2.0 * math.pi / 410.0, 1e-4], dtype=torch.float32)
        self.assertEqual(riflex.identify_intrinsic_frequency(custom_inv, 200.0), 2)
        self.assertEqual(riflex.identify_intrinsic_frequency(custom_inv, 390.0), 3)

    def test_period_expansion_eliminates_cosine_wrap_around_and_preserves_other_frequencies(self):
        inv = riflex.default_h3_inv_freq(16, base=10000.0)
        l_train = riflex.h3_rope_span_for_frames(362)
        for ext_frames in (498, 668, 991):
            l_ext = riflex.h3_rope_span_for_frames(ext_frames)
            depressed, meta = riflex.depress_intrinsic_frequency(
                inv, l_train, l_ext, safety_gamma=riflex.DEFAULT_SAFETY_GAMMA
            )
            k_star = meta["intrinsic_index"]
            self.assertTrue(meta["applied"])
            self.assertEqual(k_star, 8)

            # High-frequency local motion (j < k*) and low-frequency global drift-free slots (j > k*)
            # must be bit-for-bit untouched.
            self.assertTrue(torch.equal(depressed[:k_star], inv[:k_star]))
            self.assertTrue(torch.equal(depressed[k_star + 1 :], inv[k_star + 1 :]))

            # Expanded period must strictly exceed L_ext so relative phase Delta_t * theta'_{k*} < 2*pi across [0, L_ext].
            new_period = (2.0 * math.pi) / float(depressed[k_star].item())
            self.assertGreater(new_period, l_ext)
            self.assertAlmostEqual(
                float(depressed[k_star].item()),
                (2.0 * math.pi) / (riflex.DEFAULT_SAFETY_GAMMA * l_ext),
                places=6,
            )

            # Verify wrap-around elimination: baseline cos(t * theta_k*) completes a full 2*pi cycle when l_ext >= N_8
            # and rises back to +1.0, whereas depressed cos(t * theta'_{k*}) stays strictly below 2*pi phase.
            max_phase_depressed = l_ext * float(depressed[k_star].item())
            self.assertLess(max_phase_depressed, 2.0 * math.pi)
            if ext_frames >= 396:
                max_phase_baseline = l_ext * float(inv[k_star].item())
                self.assertGreater(max_phase_baseline, 2.0 * math.pi)

    def test_l_ext_le_l_train_is_exact_identity(self):
        inv = riflex.default_h3_inv_freq(16, base=10000.0)
        l_train = riflex.h3_rope_span_for_frames(362)
        for frames in (22, 124, 243, 362):
            l_ext = riflex.h3_rope_span_for_frames(frames)
            out, meta = riflex.depress_intrinsic_frequency(inv, l_train, l_ext)
            self.assertFalse(meta["applied"])
            self.assertTrue(torch.equal(out, inv))
            self.assertIsNot(out, inv)

    def test_fp16_and_bf16_safety_without_overflow_or_wrap(self):
        # Include ultra-low frequency 1e-5 whose period 2*pi / 1e-5 = 628,318 exceeds fp16 max (65504).
        raw = torch.tensor([1.0, 0.1, 2.0 * math.pi / 600.0, 1e-5], dtype=torch.float32)
        for dtype in (torch.float16, torch.bfloat16, torch.float32):
            inv = raw.to(dtype=dtype)
            self.assertEqual(riflex.identify_intrinsic_frequency(inv, 603.33), 2)
            out, meta = riflex.depress_intrinsic_frequency(inv, 603.33, 1200.0, safety_gamma=1.02)
            self.assertEqual(out.dtype, dtype)
            self.assertTrue(torch.isfinite(out).all())
            self.assertTrue(meta["applied"])
            self.assertTrue(torch.equal(out[:2], inv[:2]))
            self.assertTrue(torch.equal(out[3:], inv[3:]))
            realized_period = (2.0 * math.pi) / float(out[2].to(torch.float64).item())
            self.assertGreaterEqual(realized_period, 1.02 * 1200.0 - 1e-6)
            self.assertGreater(realized_period, 1200.0)

    def test_axial_3d_rope_and_model_patcher_non_mutation(self):
        base_patcher = _make_patcher()
        dm = base_patcher.model.diffusion_model
        orig_inv = dm.rope.inv_freq.clone()

        patched, receipt = riflex.patch_model(base_patcher, mode="auto")
        self.assertNotIn("h3c_riflex", base_patcher.model_options)
        self.assertIn("h3c_riflex", patched.model_options)

        # 1. Native length (124f <= 362f): exact identity vs unpatched model
        v_short, a_short = _make_av_segment(124)
        dm.forward([v_short, a_short], torch.tensor([500.0]), torch.zeros((1, 8, 16)))
        baseline_short_angles = dm.last_angles.clone()

        topts_patched = patched.model_options["transformer_options"]
        dm.forward([v_short, a_short], torch.tensor([500.0]), torch.zeros((1, 8, 16)), transformer_options=topts_patched)
        self.assertEqual(receipt.calls, 1)
        self.assertEqual(receipt.active_calls, 0)
        self.assertTrue(torch.equal(dm.last_angles, baseline_short_angles))

        # 2. Extrapolated length (498f > 362f): temporal k*=8 depressed, spatial H/W and non-k* T bit-exact!
        v_long, a_long = _make_av_segment(498, dtype=torch.bfloat16)
        dm.forward([v_long, a_long], torch.tensor([500.0]), torch.zeros((1, 8, 16)))
        baseline_long_angles = dm.last_angles.clone()
        baseline_long_table = dm.last_rotation_table.clone()

        dm.forward([v_long, a_long], torch.tensor([500.0]), torch.zeros((1, 8, 16)), transformer_options=topts_patched)
        patched_long_angles = dm.last_angles.clone()
        patched_long_table = dm.last_rotation_table.clone()

        self.assertEqual(receipt.calls, 2)
        self.assertEqual(receipt.active_calls, 1)
        # Buffer on shared diffusion_model was never mutated, and temporary method override is cleaned up
        self.assertTrue(torch.equal(dm.rope.inv_freq, orig_inv))
        self.assertNotIn("rope_freqs", dm.__dict__)

        # Angles layout: [T(0..15), H(16..31), W(32..47), T(48..63), H(64..79), W(80..95)]
        # Spatial H (16..32) and W (32..48) in rotation table must match baseline bit-for-bit
        self.assertTrue(torch.equal(patched_long_table[:, :, :, 16:32], baseline_long_table[:, :, :, 16:32]))
        self.assertTrue(torch.equal(patched_long_table[:, :, :, 32:48], baseline_long_table[:, :, :, 32:48]))
        # Non-intrinsic temporal slots (j != 8) must match baseline bit-for-bit
        for j in range(16):
            if j == 8:
                self.assertFalse(torch.equal(patched_long_angles[:, j], baseline_long_angles[:, j]))
            else:
                self.assertTrue(torch.equal(patched_long_angles[:, j], baseline_long_angles[:, j]))

        # 3. Exception safety: dm.__dict__ is still restored if _forward raises
        dm.fail_inside_forward = True
        with self.assertRaisesRegex(RuntimeError, "simulated forward error"):
            dm.forward(
                [v_long, a_long], torch.tensor([500.0]), torch.zeros((1, 8, 16)), transformer_options=topts_patched
            )
        self.assertNotIn("rope_freqs", dm.__dict__)
        self.assertTrue(torch.equal(dm.rope.inv_freq, orig_inv))

    def test_context_windows_riflex_integration(self):
        base_patcher = _make_patcher()

        class _StubCore:
            @staticmethod
            def execute(model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                m = model.clone()
                m.model_options["stub_cw"] = (length, overlap, fuse_method, freenoise, split_conds_to_windows)
                return types.SimpleNamespace(args=(m,))

        # Default riflex_extrapolation=False adds no h3c_riflex wrapper
        m_off, used_off = windows.apply(base_patcher, 498, 39, "pyramid", True, False, core=_StubCore)
        self.assertEqual(used_off["riflex_mode"], "off")
        self.assertNotIn("h3c_riflex", m_off.model_options)

        # riflex_extrapolation="auto" or True attaches RIFLEx cleanly
        for flag, expected_mode in (("auto", "auto"), (True, "on"), ("on", "on")):
            m_on, used_on = windows.apply(
                base_patcher, 498, 39, "pyramid", True, False, core=_StubCore, riflex_extrapolation=flag
            )
            self.assertEqual(used_on["riflex_mode"], expected_mode)
            self.assertIn("h3c_riflex", m_on.model_options)

    def test_context_windows_execute_single_window_riflex_without_core(self):
        base_patcher = _make_patcher()
        orig_core = windows._core
        windows._core = lambda: (_ for _ in ()).throw(AssertionError("_core must not be called on window skip"))
        try:
            # 1. Single-window 498f clip (context_length=515) with "auto" and "on" skips windowing and attaches RIFLEx.
            for mode in ("auto", "on"):
                out = windows.H3C_ContextWindows.execute(
                    base_patcher,
                    515,
                    39,
                    "pyramid",
                    True,
                    False,
                    segment=types.SimpleNamespace(frames=498),
                    min_frames=0,
                    riflex_extrapolation=mode,
                )
                patched_model, info = out.args
                self.assertIsNot(patched_model, base_patcher)
                self.assertNotIn("h3c_riflex", base_patcher.model_options)
                self.assertIn("h3c_riflex", patched_model.model_options)
                self.assertEqual(patched_model.model_options["h3c_riflex"]["mode"], mode)
                self.assertIn("skipped", info)
                self.assertIn(f"RIFLEx={mode}", info)

            # 2. min_frames skip on 498f clip with riflex_extrapolation="on" still attaches RIFLEx.
            out_min = windows.H3C_ContextWindows.execute(
                base_patcher,
                124,
                39,
                "pyramid",
                True,
                False,
                segment=types.SimpleNamespace(frames=498),
                min_frames=600,
                riflex_extrapolation="on",
            )
            min_model, min_info = out_min.args
            self.assertIsNot(min_model, base_patcher)
            self.assertNotIn("h3c_riflex", base_patcher.model_options)
            self.assertIn("h3c_riflex", min_model.model_options)
            self.assertEqual(min_model.model_options["h3c_riflex"]["mode"], "on")
            self.assertIn("RIFLEx=on", min_info)

            # 3. Short 200f clip with riflex_extrapolation="auto" skips both sliding windows and RIFLEx.
            out_short = windows.H3C_ContextWindows.execute(
                base_patcher,
                515,
                39,
                "pyramid",
                True,
                False,
                segment=types.SimpleNamespace(frames=200),
                min_frames=0,
                riflex_extrapolation="auto",
            )
            short_model, short_info = out_short.args
            self.assertIs(short_model, base_patcher)
            self.assertNotIn("h3c_riflex", short_model.model_options)
            self.assertNotIn("RIFLEx", short_info)
        finally:
            windows._core = orig_core


class SeamRefinerMathAndIntegrationTests(unittest.TestCase):
    def _build_three_segment_chain(self, dtype: torch.dtype = torch.float32):
        # Seg 1: 124f (37 tokens, fresh)
        # Seg 2: 124f with 39f (12 tokens) carry -> adds 85f (25 new tokens), seam 1 at token 37
        # Seg 3: 90f (27 tokens) with 22f (7 tokens) carry -> adds 68f (20 new tokens), seam 2 at token 62
        # Total: 37 + 25 + 20 = 82 tokens = 277f
        v1, a1 = _make_av_segment(124, fill_base=0.0, dtype=dtype)
        v2, a2 = _make_av_segment(124, fill_base=10.0, dtype=dtype)
        v3, a3 = _make_av_segment(90, fill_base=20.0, dtype=dtype)
        # Match carried overlap so join_chain stitches cleanly while leaving distinct values at new tokens
        v2[:, :, :12] = v1[:, :, -12:]
        v3[:, :, :7] = v2[:, :, -7:]
        parts = [(v1, a1, 0), (v2, a2, 39), (v3, a3, 22)]
        joined = latents.join_chain(parts)
        seams = seam_refiner.resolve_part_seams(parts)
        return parts, {"samples": joined}, seams

    def test_seam_positions_and_phase_aligned_window_extraction(self):
        _parts, chain_latent, seams = self._build_three_segment_chain()
        self.assertEqual([s.token_index for s in seams], [37, 62])
        self.assertEqual([s.frame_index for s in seams], [124, 209])

        for preset_frames, expected_tokens in ((39, 12), (56, 17)):
            extracted = seam_refiner.extract_seam_windows(
                chain_latent,
                [s.token_index for s in seams],
                window_frames=preset_frames,
                seam_denoise=0.35,
            )
            self.assertEqual(len(extracted), 2)
            for win in extracted:
                spec = win.spec
                self.assertEqual(spec.window_frames, preset_frames)
                self.assertEqual(spec.window_tokens, expected_tokens)
                # CRITICAL H3 (1, 4, 4, 4, 4) phase invariant: start_token % 5 == 0!
                self.assertEqual(spec.start_token % 5, 0)
                for local_idx in range(spec.window_tokens):
                    self.assertEqual(
                        timing.FRAME_PER_TOKEN[(spec.start_token + local_idx) % 5],
                        timing.FRAME_PER_TOKEN[local_idx % 5],
                    )

                v_mask, a_mask = win.latent["noise_mask"].tensors
                # Outer >= 5-token anchor margins must be strictly 0.0 (boundary stitch error == 0.0)
                self.assertEqual(float(v_mask[:, :, :5].abs().max().item()), 0.0)
                self.assertEqual(float(v_mask[:, :, -5:].abs().max().item()), 0.0)
                self.assertEqual(float(a_mask[..., : spec.audio_left_anchor_ticks].abs().max().item()), 0.0)
                self.assertEqual(float(a_mask[..., -spec.audio_right_anchor_ticks :].abs().max().item()), 0.0)

                # Peak hits exact configured seam_denoise across 2..4 interior tokens
                v_1d = v_mask[0, 0, :, 0, 0]
                active_tokens = int((v_1d > 0.0).sum().item())
                self.assertGreaterEqual(active_tokens, 2)
                self.assertLessEqual(active_tokens, 4)
                self.assertAlmostEqual(float(v_1d.max().item()), 0.35, places=6)
                self.assertAlmostEqual(float(a_mask.max().item()), 0.35, places=6)

    def test_c0_c1_raised_cosine_continuity_and_av_clock_alignment(self):
        # Analytical & finite-difference C0/C1 continuity check across anchor->ramp and ramp->plateau junctions
        center, plateau, ramp, peak = 6.5, 0.5, 2.0, 0.40
        eps = 1e-4
        for junction in (center - plateau - ramp, center - plateau, center + plateau, center + plateau + ramp):
            pts = torch.tensor([junction - eps, junction, junction + eps], dtype=torch.float32)
            vals = seam_refiner.c1_raised_cosine_envelope(pts, center, plateau, ramp, peak=peak)
            # C0 continuity: left and right limits match value at junction
            self.assertLess(float((vals[0] - vals[1]).abs().item()), 1e-5)
            self.assertLess(float((vals[2] - vals[1]).abs().item()), 1e-5)
            # C1 continuity: left and right derivatives both vanish -> 0 at all 4 junctions!
            d_left = float((vals[1] - vals[0]).item()) / eps
            d_right = float((vals[2] - vals[1]).item()) / eps
            self.assertLess(abs(d_left), 1e-3)
            self.assertLess(abs(d_right), 1e-3)

        # Verify joint Audio (40 Hz) + Video (24 fps) mask peak alignment
        spec = seam_refiner.plan_seam_window(82, timing.ticks_for_frames(277), 37, window_frames=56, seam_denoise=0.35)
        v_unit, a_unit = seam_refiner.build_seam_window_profiles(spec)
        # Video peak tokens are local indices 6 & 7 (seam sits between token 6 and token 7 -> local frame 22)
        self.assertAlmostEqual(float(v_unit[6].item()), 1.0, places=6)
        self.assertAlmostEqual(float(v_unit[7].item()), 1.0, places=6)
        # Local frame 22 corresponds to 22 * 40 / 24 = 36.67 audio ticks; peak audio ticks must include tick 36/37
        self.assertAlmostEqual(float(a_unit[36].item()), 1.0, places=5)
        self.assertAlmostEqual(float(a_unit[37].item()), 1.0, places=5)

        # refine_audio=False produces an all-zero audio mask while keeping video mask active
        spec_silent = seam_refiner.plan_seam_window(
            82, timing.ticks_for_frames(277), 37, window_frames=56, seam_denoise=0.35, refine_audio=False
        )
        v_m, a_m = seam_refiner.build_seam_denoise_mask(spec_silent, (1, 24, 17, 4, 4), (1, 32, 2, 93))
        self.assertAlmostEqual(float(v_m.max().item()), 0.35, places=6)
        self.assertEqual(float(a_m.abs().max().item()), 0.0)

    def test_lossless_splice_back_identity_and_zero_boundary_error(self):
        for dtype in (torch.float16, torch.bfloat16, torch.float32):
            _parts, chain_latent, seams = self._build_three_segment_chain(dtype=dtype)
            orig_v, orig_a = chain_latent["samples"].tensors
            extracted = seam_refiner.extract_seam_windows(chain_latent, [s.token_index for s in seams], window_frames=56)

            # 1. Exact bit-for-bit identity when refined windows are unchanged across fp16/bf16/fp32
            unchanged = seam_refiner.splice_seam_windows(chain_latent, [(w, w.latent) for w in extracted])
            up_v, up_a = unchanged["samples"].tensors
            self.assertEqual(up_v.dtype, dtype)
            self.assertEqual(up_a.dtype, dtype)
            self.assertTrue(torch.equal(up_v, orig_v))
            self.assertTrue(torch.equal(up_a, orig_a))

            # 2. Perturb EVERY token of the refined window (simulating 0.001 conditioning noise on mask==0 anchors
            # plus strong seam smoothing in the middle) and verify outer >=5-token anchors have 0.0 stitch error!
            perturbed_pairs = []
            for w in extracted:
                wv, wa = w.latent["samples"].tensors
                # Add +0.25 everywhere including outer anchors
                mod_v = (wv.float() + 0.25).to(dtype)
                mod_a = (wa.float() + 0.25).to(dtype)
                perturbed_pairs.append((w, {"samples": comfy.nested_tensor.NestedTensor((mod_v, mod_a))}))

            spliced = seam_refiner.splice_seam_windows(chain_latent, perturbed_pairs)
            sp_v, sp_a = spliced["samples"].tensors

            for w in extracted:
                t0, t1 = w.spec.start_token, w.spec.start_token + w.spec.window_tokens
                # Outer >= 5-token anchor margins must remain 100% bit-exact original!
                self.assertTrue(torch.equal(sp_v[:, :, t0 : t0 + 5], orig_v[:, :, t0 : t0 + 5]))
                self.assertTrue(torch.equal(sp_v[:, :, t1 - 5 : t1], orig_v[:, :, t1 - 5 : t1]))
                # Interior seam boundary tokens (local 6 & 7) took the full +0.25 refinement, while shoulders (5 & 8) feathered 0.5
                if dtype == torch.float32:
                    self.assertAlmostEqual(
                        float((sp_v[:, :, t0 + 6] - orig_v[:, :, t0 + 6]).mean().item()), 0.25, places=6
                    )
                    self.assertAlmostEqual(
                        float((sp_v[:, :, t0 + 7] - orig_v[:, :, t0 + 7]).mean().item()), 0.25, places=6
                    )
                    self.assertAlmostEqual(
                        float((sp_v[:, :, t0 + 5] - orig_v[:, :, t0 + 5]).mean().item()), 0.125, places=6
                    )
                    self.assertAlmostEqual(
                        float((sp_v[:, :, t0 + 8] - orig_v[:, :, t0 + 8]).mean().item()), 0.125, places=6
                    )

    def test_flagged_seam_selection_and_end_to_end_refine_driver(self):
        _parts, chain_latent, seams = self._build_three_segment_chain()
        seam_tokens = [s.token_index for s in seams]  # [37, 62]
        metrics = [
            {"status": "ok", "join_pop_ratio": 1.05, "boundary_luma_step": 1.2, "seam_freeze": False, "seam_flash": False},
            {"status": "ok", "join_pop_ratio": 1.85, "boundary_luma_step": 2.0, "seam_freeze": False, "seam_flash": False},
        ]
        flagged = seam_refiner.select_flagged_seams(seam_tokens, metrics)
        self.assertEqual(flagged, [62])

        visited_seams = []

        def _fake_sampler(win_latent, spec):
            visited_seams.append(spec.seam_token)
            v, a = win_latent["samples"].tensors
            vm, am = win_latent["noise_mask"].tensors
            return {
                "samples": comfy.nested_tensor.NestedTensor(
                    (v + vm.to(v.dtype) * 0.5, a + am.to(a.dtype) * 0.5)
                )
            }

        refined, specs = seam_refiner.refine_chain_seams(
            chain_latent, seam_tokens, _fake_sampler, seam_metrics=metrics, only_flagged=True
        )
        self.assertEqual(visited_seams, [62])
        self.assertEqual(len(specs), 1)
        # First seam region around token 37 was untouched!
        orig_v = chain_latent["samples"].tensors[0]
        ref_v = refined["samples"].tensors[0]
        self.assertTrue(torch.equal(ref_v[:, :, :55], orig_v[:, :, :55]))
        self.assertFalse(torch.equal(ref_v[:, :, 61:63], orig_v[:, :, 61:63]))

    def test_join_chain_seams_only_and_long_merge_seam_positions(self):
        # Verify long_merge.seam_positions matches continuing Timeline boxes
        doc = {
            "version": 1,
            "prompt": "",
            "context_frames": 39,
            "boxes": [
                {"id": "b1", "frames": 124, "prompt": "one", "seed": 1, "cut": True, "first": "", "last": ""},
                {"id": "b2", "frames": 85, "prompt": "two", "seed": 2, "cut": False, "first": "", "last": ""},
                {"id": "b3", "frames": 68, "prompt": "three", "seed": 3, "cut": False, "first": "", "last": ""},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        tl_seams = long_merge.seam_positions(parsed)
        self.assertEqual([s["frame"] for s in tl_seams], [124, 209])
        self.assertEqual([s["token"] for s in tl_seams], [37, 62])

        # Verify windows.chain_latent backward-compatible full_chain vs opt-in seams_only
        parts, _chain_lat, _seams = self._build_three_segment_chain()
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = store.empty_manifest("seq")
            specs = [
                (1, "seg_0001", 124, 0, parts[0][0], parts[0][1]),
                (2, "seg_0002", 124, 39, parts[1][0], parts[1][1]),
                (3, "seg_0003", 90, 22, parts[2][0], parts[2][1]),
            ]
            for idx, stem, frames, ctx, vid, aud in specs:
                entry = {"index": idx, "stem": stem, "frames": frames, "context_frames": ctx}
                store.save_segment(tmpdir, entry, vid, aud, None)
                manifest["segments"].append(entry)
            store.write_manifest(tmpdir, manifest)

            full_lat, full_info = windows.chain_latent(tmpdir, manifest, 1, 0)
            self.assertNotIn("noise_mask", full_lat)
            self.assertEqual(full_info, "H3 Join Chain: segments 1-3, 277 frames")

            seams_lat, seams_info = windows.chain_latent(
                tmpdir, manifest, 1, 0, refine_mode="seams_only", seam_denoise=0.35, seam_window_frames=56
            )
            self.assertIn("noise_mask", seams_lat)
            self.assertIn("seams_only: 2 seams", seams_info)
            vm, am = seams_lat["noise_mask"].tensors
            self.assertEqual(tuple(vm.shape), (1, 1, 82, 4, 4))
            self.assertEqual(tuple(am.shape), (1, 1, 2, timing.ticks_for_frames(277)))
            # Non-seam regions (start of Seg 1, middle of Seg 2, end of Seg 3) are strictly 0.0
            self.assertEqual(float(vm[:, :, :35].abs().max().item()), 0.0)
            self.assertEqual(float(vm[:, :, 40:60].abs().max().item()), 0.0)
            self.assertEqual(float(vm[:, :, 65:].abs().max().item()), 0.0)
            # Seam tokens 36..37 and 61..62 peak at 0.35
            self.assertAlmostEqual(float(vm[0, 0, 36, 0, 0].item()), 0.35, places=6)
            self.assertAlmostEqual(float(vm[0, 0, 37, 0, 0].item()), 0.35, places=6)
            self.assertAlmostEqual(float(vm[0, 0, 61, 0, 0].item()), 0.35, places=6)
            self.assertAlmostEqual(float(vm[0, 0, 62, 0, 0].item()), 0.35, places=6)

    def test_join_chain_rejects_continuing_first_segment(self):
        parts, _chain_lat, _seams = self._build_three_segment_chain()
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = store.empty_manifest("seq_mid_start")
            specs = [
                (1, "seg_0001", 124, 0, parts[0][0], parts[0][1]),
                (2, "seg_0002", 124, 39, parts[1][0], parts[1][1]),
                (3, "seg_0003", 90, 22, parts[2][0], parts[2][1]),
            ]
            for idx, stem, frames, ctx, vid, aud in specs:
                entry = {"index": idx, "stem": stem, "frames": frames, "context_frames": ctx}
                store.save_segment(tmpdir, entry, vid, aud, None)
                manifest["segments"].append(entry)
            store.write_manifest(tmpdir, manifest)

            for refine_mode in ("full_chain", "seams_only"):
                for last in (3, 0, 2):
                    with mock.patch.object(store, "load_segment_latents", wraps=store.load_segment_latents) as load_spy:
                        with self.assertRaisesRegex(ValueError, r"segment 2.*fresh segment.*0 context"):
                            windows.chain_latent(tmpdir, manifest, 2, last, refine_mode=refine_mode)
                        load_spy.assert_not_called()

    def test_join_chain_rejects_trimmed_last_segment(self):
        parts, _chain_lat, _seams = self._build_three_segment_chain()
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = store.empty_manifest("seq_trimmed_tail")
            specs = [
                (1, "seg_0001", 124, 0, None, parts[0][0], parts[0][1]),
                (2, "seg_0002", 124, 39, None, parts[1][0], parts[1][1]),
                (3, "seg_0003", 90, 22, 60, parts[2][0], parts[2][1]),
            ]
            for idx, stem, frames, ctx, played_override, vid, aud in specs:
                entry = {"index": idx, "stem": stem, "frames": frames, "context_frames": ctx}
                if played_override is not None:
                    entry["played"] = played_override
                store.save_segment(tmpdir, entry, vid, aud, None)
                manifest["segments"].append(entry)
            store.write_manifest(tmpdir, manifest)

            for refine_mode in ("full_chain", "seams_only"):
                with self.assertRaisesRegex(ValueError, r"segment 3.*dropped generated tail frames"):
                    windows.chain_latent(tmpdir, manifest, 1, 3, refine_mode=refine_mode)
                with self.assertRaisesRegex(ValueError, r"segment 3.*dropped generated tail frames"):
                    windows.chain_latent(tmpdir, manifest, 1, 0, refine_mode=refine_mode)

            # Single-segment join whose only segment dropped tail frames must also fail.
            single_manifest = store.empty_manifest("seq_trimmed_single")
            single_entry = {"index": 1, "stem": "seg_0001", "frames": 124, "context_frames": 0, "played": 100}
            single_manifest["segments"].append(single_entry)
            for refine_mode in ("full_chain", "seams_only"):
                with self.assertRaisesRegex(ValueError, r"segment 1.*dropped generated tail frames"):
                    windows.chain_latent(tmpdir, single_manifest, 1, 1, refine_mode=refine_mode)

    def test_join_chain_fresh_multi_scene_cut_and_single_segment(self):
        v1, a1 = _make_av_segment(124, fill_base=0.0)
        v2, a2 = _make_av_segment(124, fill_base=1.0)
        v2[:, :, :12] = v1[:, :, -12:]
        # Scene 2 starts fresh at segment 3 (context_frames == 0), continued by segment 4 (context_frames == 39).
        v3, a3 = _make_av_segment(124, fill_base=2.0)
        v4, a4 = _make_av_segment(124, fill_base=3.0)
        v4[:, :, :12] = v3[:, :, -12:]

        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = store.empty_manifest("seq_multi_scene")
            specs = [
                (1, "seg_0001", 124, 0, v1, a1),
                (2, "seg_0002", 124, 39, v2, a2),
                (3, "seg_0003", 124, 0, v3, a3),
                (4, "seg_0004", 124, 39, v4, a4),
            ]
            for idx, stem, frames, ctx, vid, aud in specs:
                entry = {"index": idx, "stem": stem, "frames": frames, "context_frames": ctx}
                store.save_segment(tmpdir, entry, vid, aud, None)
                manifest["segments"].append(entry)
            store.write_manifest(tmpdir, manifest)

            expected_frames = 124 + (124 - 39)  # 209 frames -> 62 video tokens
            expected_tokens = timing.tokens_for_frames(expected_frames)
            expected_ticks = timing.ticks_for_frames(expected_frames)

            for ctx_variant in (0, None, "omit"):
                test_manifest = {
                    **manifest,
                    "segments": [dict(seg) for seg in manifest["segments"]],
                }
                if ctx_variant == "omit":
                    test_manifest["segments"][2].pop("context_frames", None)
                else:
                    test_manifest["segments"][2]["context_frames"] = ctx_variant

                full_lat, full_info = windows.chain_latent(tmpdir, test_manifest, 3, 4, refine_mode="full_chain")
                self.assertNotIn("noise_mask", full_lat)
                self.assertEqual(full_info, f"H3 Join Chain: segments 3-4, {expected_frames} frames")
                joined_v, joined_a = full_lat["samples"].tensors
                self.assertEqual(int(joined_v.shape[2]), expected_tokens)
                self.assertEqual(int(joined_a.shape[-1]), expected_ticks)

                seams_lat, seams_info = windows.chain_latent(
                    tmpdir,
                    test_manifest,
                    3,
                    4,
                    refine_mode="seams_only",
                    seam_denoise=0.35,
                    seam_window_frames=56,
                )
                self.assertIn("noise_mask", seams_lat)
                self.assertIn(f"H3 Join Chain: segments 3-4, {expected_frames} frames", seams_info)
                self.assertIn("seams_only: 1 seam,", seams_info)
                vm, am = seams_lat["noise_mask"].tensors
                self.assertEqual(tuple(vm.shape), (1, 1, expected_tokens, 4, 4))
                self.assertEqual(tuple(am.shape), (1, 1, 2, expected_ticks))
                self.assertEqual(float(vm[:, :, :35].abs().max().item()), 0.0)
                self.assertEqual(float(vm[:, :, 40:].abs().max().item()), 0.0)
                self.assertAlmostEqual(float(vm[0, 0, 36, 0, 0].item()), 0.35, places=6)
                self.assertAlmostEqual(float(vm[0, 0, 37, 0, 0].item()), 0.35, places=6)

            # Single-segment fresh join (first == last) continues to work in both modes.
            single_full, single_full_info = windows.chain_latent(tmpdir, manifest, 3, 3, refine_mode="full_chain")
            self.assertEqual(single_full_info, "H3 Join Chain: segments 3-3, 124 frames")
            self.assertEqual(int(single_full["samples"].tensors[0].shape[2]), timing.tokens_for_frames(124))

            single_seams, single_seams_info = windows.chain_latent(tmpdir, manifest, 3, 3, refine_mode="seams_only")
            self.assertIn("H3 Join Chain: segments 3-3, 124 frames", single_seams_info)
            self.assertIn("seams_only: 0 seams,", single_seams_info)
            self.assertEqual(float(single_seams["noise_mask"].tensors[0].abs().max().item()), 0.0)

    def test_1000_plus_frame_chain_protected_non_windowed_seam_sampling(self):
        # Build a 1,059-frame chain (13 segments: 124f + 12 * 78f? Exact H3 grid: 124f + 11 * 85f = 1,059f -> 312 tokens!)
        from tests.python.test_protection_sampling import run as run_cpu_sampler

        parts = []
        v0, a0 = _make_av_segment(124, fill_base=0.5)
        parts.append((v0, a0, 0))
        prev_v = v0
        for idx in range(1, 12):
            # Continue the 0.1/token slope smoothly from prev_v[:, :, -12] across clean joins; inject a +3.0 jump only at idx == 6!
            carry_base = float(prev_v[0, 0, -12, 0, 0].item())
            vi, ai = _make_av_segment(124, fill_base=carry_base)
            if idx == 6:
                vi[:, :, 12:] = vi[:, :, 12:] + 3.0
            vi[:, :, :12] = prev_v[:, :, -12:]
            parts.append((vi, ai, 39))
            prev_v = vi

        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = store.empty_manifest("long_chain")
            for idx, (vid, aud, ctx) in enumerate(parts, start=1):
                width, height = latents.pixel_size(vid)
                entry = {
                    "index": idx,
                    "stem": store.stem(idx),
                    "frames": 124,
                    "context_frames": ctx,
                    "latent_width": width,
                    "latent_height": height,
                    "created": f"2026-12-25T22:00:{idx:02d}",
                    "timeline": {"box": f"b{idx}"},
                }
                store.save_segment(tmpdir, entry, vid, aud, None)
                manifest["segments"].append(entry)
            store.write_manifest(tmpdir, manifest)
            root_entry = manifest["segments"][0]

            chain_lat, _ = windows.chain_latent(tmpdir, manifest, 1, 0)
            joined = chain_lat["samples"]
            seams = seam_refiner.resolve_part_seams(parts)
            total_frames = timing.frames_for_tokens(int(joined.tensors[0].shape[2]))
            self.assertEqual(total_frames, 1059)
            self.assertEqual(len(seams), 11)

            # Auto-detect only the single high-jump seam (idx 6 -> token 37 + 5*25 = 162) via latent jump ratio!
            all_seam_tokens = [s.token_index for s in seams]
            flagged = seam_refiner.select_flagged_seams(all_seam_tokens, chain_video=joined.tensors[0])
            self.assertEqual(flagged, [162])

            base_model = _make_patcher()
            base_model.model.model_sampling = types.SimpleNamespace(audio_scale=3.0)

            def _protected_tail_sample(win_lat, spec):
                win_obj = seam_refiner.extract_seam_windows(chain_lat, [spec.seam_token], window_frames=spec.window_frames)[0]
                prot_model, prepared, receipt = seam_refiner.protect_seam_window(
                    base_model,
                    win_obj,
                    folder=tmpdir,
                    source_entry=root_entry,
                    feature_guard=0.0,
                    strength=0.7,
                )
                (normal_out, _denoised), _guider = run_cpu_sampler(prot_model, prepared, steps=4)
                self.assertTrue(receipt.complete)
                return normal_out

            refined, specs = seam_refiner.refine_chain_seams(
                chain_lat, all_seam_tokens, _protected_tail_sample, only_flagged=True, window_frames=56
            )
            self.assertEqual([s.seam_token for s in specs], [162])
            orig_v, orig_a = joined.tensors
            ref_v, ref_a = refined["samples"].tensors
            # Everything outside the single refined 56f window [155..172) plus its outer 5-token anchors [155..160) & [167..172)
            # is 100% bit-for-bit untouched across the entire 1,059-frame chain!
            self.assertTrue(torch.equal(ref_v[:, :, :160], orig_v[:, :, :160]))
            self.assertTrue(torch.equal(ref_v[:, :, 167:], orig_v[:, :, 167:]))
            self.assertFalse(torch.equal(ref_v[:, :, 161:163], orig_v[:, :, 161:163]))
            self.assertEqual(ref_a.shape, orig_a.shape)


if __name__ == "__main__":
    unittest.main()
