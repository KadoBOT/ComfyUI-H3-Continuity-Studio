import json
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
from comfy.ldm.minimax.model import PackedLayout
from comfy.nested_tensor import NestedTensor
from h3_continuity import nodes, protection, store, timeline, timing
from tests.python.test_protection_attention import tiny_model
from tests.python.test_protection_latent import carried
from tests.python.test_protection_sampling import patcher, run


def tiny_patcher():
    core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
    torch.nn.Module.__init__(core)
    core.diffusion_model = tiny_model()
    core.latent_format = comfy.latent_formats.MiniMaxH3AV()
    core.model_sampling = types.SimpleNamespace(audio_scale=3.0)
    core.latent_shapes = None
    return comfy.model_patcher.ModelPatcher(core, torch.device('cpu'), torch.device('cpu'))


def _spatial_hf_rms(h_slice, span, hp, wp):
    d = h_slice.shape[1]
    ctx = h_slice.float().reshape(span, hp, wp, d).permute(0, 3, 1, 2)
    smooth = torch.nn.functional.avg_pool2d(
        torch.nn.functional.pad(ctx, (1, 1, 1, 1), mode='replicate'), kernel_size=3, stride=1)
    fine = ctx - smooth
    return fine.pow(2).mean(dim=(1, 2, 3)).sqrt()


class FeatureGuardTest(unittest.TestCase):
    def test_damp_context_tokens_hf_damps_prefix_only_with_exact_mean_and_taper(self):
        torch.manual_seed(101)
        layout = PackedLayout(4, 6, 8, 8, 4)
        hp, wp = 4, 4
        frame_tokens = hp * wp
        va, vb, _ = next(s for s in layout.segments if s[2] == 'video')
        h = torch.randn(layout.seq_len, 32, dtype=torch.float32) * 0.2
        # Inject checkerboard HF across all 6 video frames so prefix and generated/ending start equally noisy.
        grid = torch.zeros(6, hp, wp, 32)
        grid[:, ::2, ::2, :] = 1.5
        grid[:, 1::2, 1::2, :] = 1.5
        h[va:vb] += grid.reshape(6 * frame_tokens, 32)
        orig = h.clone()

        h_out, applied = protection._damp_context_tokens_hf(h, layout, prefix_steps=3, strength=0.8)
        self.assertTrue(applied)
        self.assertIs(h_out, h)

        # Text, audio, generated frames (3..4) and ending frame (5) stay bit-identical.
        self.assertTrue(torch.equal(h_out[:va], orig[:va]))
        self.assertTrue(torch.equal(h_out[va + 3 * frame_tokens:], orig[va + 3 * frame_tokens:]))

        # Prefix HF drops monotonically with taper: oldest (slot 0) damps more than seam-adjacent (slot 2).
        before_hf = _spatial_hf_rms(orig[va:va + 3 * frame_tokens], 3, hp, wp)
        after_hf = _spatial_hf_rms(h_out[va:va + 3 * frame_tokens], 3, hp, wp)
        drops = before_hf - after_hf
        self.assertGreater(drops[0].item(), drops[1].item())
        self.assertGreater(drops[1].item(), drops[2].item())
        self.assertGreater(drops[2].item(), 0.0)

        # Exact spatial mean preserved per (slot, hidden_dim).
        before_mean = orig[va:va + 3 * frame_tokens].reshape(3, frame_tokens, 32).mean(dim=1)
        after_mean = h_out[va:va + 3 * frame_tokens].reshape(3, frame_tokens, 32).mean(dim=1)
        self.assertTrue(torch.allclose(after_mean, before_mean, atol=1e-5))

        # Single-token prefix (span == 1) uses 0.5 taper; tiny spatial grid (hp < 2) safely no-ops.
        h1 = orig.clone()
        h1_out, applied1 = protection._damp_context_tokens_hf(h1, layout, prefix_steps=1, strength=0.8)
        self.assertTrue(applied1)
        self.assertTrue(torch.equal(h1_out[va + frame_tokens:], orig[va + frame_tokens:]))

        tiny_layout = PackedLayout(2, 3, 2, 2, 2)
        h_tiny = torch.randn(tiny_layout.seq_len, 16)
        h_tiny_orig = h_tiny.clone()
        h_tiny_out, applied_tiny = protection._damp_context_tokens_hf(h_tiny, tiny_layout, prefix_steps=2, strength=0.8)
        self.assertFalse(applied_tiny)
        self.assertTrue(torch.equal(h_tiny_out, h_tiny_orig))

        # Autograd-tracked tensor is never mutated in-place.
        h_grad = orig.clone().requires_grad_(True)
        h_grad_out, applied_grad = protection._damp_context_tokens_hf(h_grad, layout, prefix_steps=3, strength=0.8)
        self.assertTrue(applied_grad)
        self.assertIsNot(h_grad_out, h_grad)
        self.assertTrue(torch.equal(h_grad.detach(), orig))

    def test_real_tiny_model_double_block_chains_unwraps_and_isolates_base(self):
        latent, segment, front = carried()
        prepared, originals = protection.prepare_latent(latent, segment, front)
        base = tiny_patcher()
        spy_calls = []

        def third_party_block(args, extra_args):
            spy_calls.append(args['transformer_options'].get('block_index'))
            return extra_args['original_block'](args)

        # Install a third-party patch AND a stale duplicate FeatureGuard patch on block 1.
        stale_receipt = protection.ProtectionReceipt()
        stale_fg = protection._FeatureGuardBlockPatch(1, 3, 0.2, stale_receipt, previous=third_party_block)
        base.set_model_patch_replace(stale_fg, 'dit', 'double_block', 1)
        base_b1_before = base.model_options['transformer_options']['patches_replace']['dit'][('double_block', 1)]

        with mock.patch.object(protection, '_current_source'):
            model, receipt = protection.patch_model(
                base, prepared, segment, originals, front,
                dict(method=protection.METHOD, source_stamp=[1, 2]),
                feature_guard=0.60, feature_guard_blocks=(1, 2, 47))

        # Base model options were never mutated.
        self.assertIs(
            base.model_options['transformer_options']['patches_replace']['dit'][('double_block', 1)],
            base_b1_before)
        self.assertNotIn(('double_block', 2), base.model_options['transformer_options']['patches_replace']['dit'])

        # Cloned model patched blocks (1, 2) only, unwrapped stale_fg, and preserved third_party_block.
        dit_rep = model.model_options['transformer_options']['patches_replace']['dit']
        self.assertEqual(sorted(k[1] for k in dit_rep), [1, 2])
        self.assertIs(dit_rep[('double_block', 1)].previous, third_party_block)
        self.assertIsNone(dit_rep[('double_block', 2)].previous)

        # Forward pass on real tiny MiniMaxH3Model with active schedule fires both blocks + spy.
        torch.manual_seed(7)
        video = torch.randn(1, 24, 15, 4, 6)
        audio = torch.randn(1, 32, 2, 10)
        text = torch.randn(1, 7, 64)
        mask = torch.ones(1, 1, 15, 4, 6)
        mask[:, :, :12] = 0.0

        def run_fwd(topts):
            with torch.no_grad():
                return model.model.diffusion_model.forward(
                    [video.clone(), audio.clone()], torch.tensor([500.0]), text,
                    transformer_options=dict(topts), denoise_mask=mask)[0]

        # Schedule None -> strict no-op (only third-party spy runs).
        spy_calls.clear()
        out_inactive = run_fwd(model.model_options['transformer_options'])
        self.assertEqual(receipt.feature_guard_calls, 0)
        self.assertEqual(spy_calls, [1])

        # Active schedule -> Feature Guard runs on blocks 1 and 2 and alters prediction.
        spy_calls.clear()
        receipt.schedule = [1.0, 0.0]
        out_active = run_fwd(model.model_options['transformer_options'])
        receipt.schedule = None
        self.assertEqual(receipt.feature_guard_calls, 2)
        self.assertEqual(spy_calls, [1])
        self.assertFalse(torch.allclose(out_active, out_inactive, atol=1e-5))

    def test_feature_guard_validation_cut_memory_skip_and_truthful_bypass_receipt(self):
        latent, segment, front = carried(ending=True)
        prepared, originals = protection.prepare_latent(latent, segment, front)
        base = patcher()
        base.model.diffusion_model.blocks = range(48)

        for bad in (-0.1, 1.5, float('nan'), float('inf')):
            with self.assertRaisesRegex(ValueError, 'feature_guard'):
                protection.patch_model(base, prepared, segment, originals, front,
                                       dict(method=protection.METHOD, source_stamp=[1, 2]),
                                       feature_guard=bad)

        # Synthetic CpuGuider bypasses _run_blocks: must succeed cleanly and truthfully record 0.0 / None.
        with mock.patch.object(protection, '_current_source'):
            model, receipt = protection.patch_model(
                base, prepared, segment, originals, None,
                dict(method=protection.METHOD, source_stamp=[1, 2]),
                feature_guard=0.55)
            outputs, _ = run(model, prepared, steps=4)
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.feature_guard_calls, 0)
        self.assertEqual(receipt.descriptor['feature_guard'], 0.0)
        self.assertIsNone(receipt.descriptor['feature_guard_blocks'])
        for out in outputs:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], originals))
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, -7:], segment.ending_video))

        # Reroll after failure resets feature_guard_calls cleanly.
        receipt.feature_guard_calls = 99
        with mock.patch.object(protection, '_current_source'):
            with self.assertRaises(RuntimeError):
                run(model, prepared, steps=2, fail=True)
        self.assertFalse(receipt.complete)
        self.assertEqual(receipt.feature_guard_calls, 0)

        # cut_memory (originals is None) never attaches double_block patches.
        tokens = timing.tokens_for_frames(90)
        cm_latent = dict(samples=NestedTensor((torch.randn(1, 24, tokens, 4, 4),
                                               torch.randn(1, 32, 2, timing.ticks_for_frames(90)))))
        cm_plan = nodes.SegmentPlan(None, 0, 0, 90, (4, 4), None, None,
                                    protection_source=dict(status='ready', mode='cut_memory', context_noise=False))
        cm_prep, cm_orig = protection.prepare_latent(cm_latent, cm_plan)
        with mock.patch.object(protection, '_current_source'):
            cm_model, cm_receipt = protection.patch_model(
                base, cm_prep, cm_plan, cm_orig, None,
                dict(method=protection.METHOD, mode='cut_memory', source_stamp=[1, 2]),
                feature_guard=0.55)
            run(cm_model, cm_prep, steps=2)
        self.assertNotIn('patches_replace', cm_model.model_options.get('transformer_options', {}))
        self.assertEqual(cm_receipt.descriptor['feature_guard'], 0.0)
        self.assertIsNone(cm_receipt.descriptor['feature_guard_blocks'])


class DualScaleFlatMaskAndFramingMatcherTest(unittest.TestCase):
    def test_rgb_projection_constants_match_comfy_minimax_h3_video(self):
        fmt = comfy.latent_formats.MiniMaxH3Video()
        expected_factors = torch.tensor(fmt.latent_rgb_factors, dtype=torch.float32)
        expected_bias = torch.tensor(fmt.latent_rgb_factors_bias, dtype=torch.float32)
        self.assertTrue(torch.allclose(protection._H3_LATENT_RGB_FACTORS, expected_factors, atol=1e-6))
        self.assertTrue(torch.allclose(protection._H3_LATENT_RGB_BIAS, expected_bias, atol=1e-6))
        self.assertEqual(tuple(protection._H3_RGB_RIDGE_PINV.shape), (3, 24))

    def test_flat_mask_protects_sharp_edges_and_preserves_exact_spatial_mean(self):
        # 16x16 scene with crisp vertical step edge at col 7-8 and flat areas on left/right.
        anchor = torch.zeros(1, 24, 10, 16, 16, dtype=torch.float32)
        anchor[:, :, :, :, 8:] = 3.0
        # Slight uniform texture on anchor so anc_hf > 0
        torch.manual_seed(201)
        anchor = anchor + torch.randn_like(anchor) * 0.05
        stats = protection.compute_phase_stats(anchor, abs_offset=0)

        # Add identical checkerboard HF burn across flat and edge columns.
        gen = anchor.clone()
        burn = torch.zeros_like(gen)
        burn[:, :, :, ::2, ::2] = 0.50
        burn[:, :, :, 1::2, 1::2] = 0.50
        burn -= burn.mean(dim=(3, 4), keepdim=True)
        gen = gen + burn

        out = protection._stabilize_video(gen, stats, abs_offset=0, strength=1.0, match_mean=False)
        # Exact clip-wide spatial mean preserved across stabilization; direct HF damper preserves exact per-frame mean.
        self.assertTrue(torch.allclose(out.mean(dim=(2, 3, 4)), gen.mean(dim=(2, 3, 4)), atol=1e-5))
        low3, raw_high = protection._split_hf(gen, kernel_size=3)
        fm = protection._flat_mask_from_smooth(low3)
        self.assertGreater(fm[:, :, :, :, 1:5].mean().item(), 0.90)
        self.assertLess(fm[:, :, :, :, 7:9].mean().item(), 0.35)
        damped = protection._soft_knee_hf_damp(gen, stats[1].hf3_rms, fm, kernel_size=3,
                                               overshoot_ratio=protection.HF3_OVERSHOOT_RATIO,
                                               knee_headroom=protection.HF3_SOFT_KNEE_HEADROOM)
        self.assertTrue(torch.allclose(damped.mean(dim=(3, 4)), gen.mean(dim=(3, 4)), atol=1e-5))

        # Measure fractional HF attenuation in flat cols (1..4) vs edge cols (7..8): flat must damp > 2.5x more.
        _, damped_high = protection._split_hf(damped, kernel_size=3)
        flat_before = raw_high[:, :, :, :, 1:5].pow(2).mean().sqrt().item()
        flat_after = damped_high[:, :, :, :, 1:5].pow(2).mean().sqrt().item()
        edge_before = raw_high[:, :, :, :, 7:9].pow(2).mean().sqrt().item()
        edge_after = damped_high[:, :, :, :, 7:9].pow(2).mean().sqrt().item()
        flat_atten = 1.0 - flat_after / flat_before
        edge_atten = 1.0 - edge_after / edge_before
        self.assertGreater(flat_atten, edge_atten * 2.5)

        # Quiet input stays strictly untouched.
        quiet = anchor * 0.25
        quiet_out = protection._stabilize_video(quiet, stats, abs_offset=0, strength=1.0, match_mean=False)
        self.assertTrue(torch.allclose(quiet_out, quiet, atol=1e-5))

    def test_dual_scale_5x5_damps_midscale_blotches_and_skips_tiny_4x4(self):
        torch.manual_seed(202)
        anchor = torch.randn(1, 24, 10, 16, 16, dtype=torch.float32) * 0.08
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        self.assertIsNotNone(stats[0].hf5_rms)
        self.assertIsNotNone(stats[1].hf5_rms)

        # Construct 4x4 block-checkerboard mid-scale blotches (strong 5x5 residual).
        ys = (torch.arange(16) // 4) % 2
        xs = (torch.arange(16) // 4) % 2
        blotch = (((ys[:, None] ^ xs[None, :]).float() * 2.0 - 1.0) * 0.6).view(1, 1, 1, 16, 16)
        gen = anchor + blotch
        out = protection._stabilize_video(gen, stats, abs_offset=0, strength=1.0, match_mean=False)
        _, raw_hf5 = protection._split_hf(gen, kernel_size=5)
        _, out_hf5 = protection._split_hf(out, kernel_size=5)
        self.assertLess(out_hf5.pow(2).mean().sqrt().item(), raw_hf5.pow(2).mean().sqrt().item() * 0.65)
        self.assertTrue(torch.allclose(out.mean(dim=(2, 3, 4)), gen.mean(dim=(2, 3, 4)), atol=1e-5))

        # Tiny 4x4 tensors cleanly skip 5x5.
        tiny_anc = torch.randn(1, 24, 6, 4, 4) * 0.2
        tiny_stats = protection.compute_phase_stats(tiny_anc, abs_offset=0)
        self.assertIsNone(tiny_stats[0].hf5_rms)
        tiny_gen = torch.randn(1, 24, 6, 4, 4) * 0.8
        tiny_out = protection._stabilize_video(tiny_gen, tiny_stats, abs_offset=0, strength=1.0, match_mean=False)
        self.assertTrue(torch.allclose(tiny_out.mean(dim=(2, 3, 4)), tiny_gen.mean(dim=(2, 3, 4)), atol=1e-5))

    def test_framing_matcher_selects_matching_root_window_and_falls_back_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            # Build 27-token root video with distinct RGB framing in opening [0:12] vs exit [15:27].
            # Channel 9 has strong positive RGB weights (~0.53, 0.55, 0.62) in MiniMaxH3Video.
            root_video = torch.zeros(1, 24, 27, 8, 8, dtype=torch.float32)
            root_video[:, 9, :12, :, :4] = 1.5
            root_video[:, 9, :12, :, 4:] = -1.5
            root_video[:, 9, 12:, :, :4] = -1.5
            root_video[:, 9, 12:, :, 4:] = 1.5

            e1 = dict(index=1, stem='seg_0001', created='take1', frames=90, context_frames=0,
                      latent_width=128, latent_height=128, timeline=dict(box='a', layout='layout1'))
            e2 = dict(index=2, stem='seg_0002', created='take2', frames=124, context_frames=39,
                      latent_width=128, latent_height=128, timeline=dict(box='b', layout='layout1'))
            store.save_segment(folder, e1, root_video, torch.zeros(1, 32, 2, 150), None)
            store.write_manifest(folder, dict(version=1, name='test', segments=[e1, e2]))

            doc = timeline.parse(json.dumps(dict(version=1, boxes=[
                dict(id='a', frames=90, prompt='Root', seed=1),
                dict(id='b', frames=85, prompt='Cont', seed=2),
                dict(id='c', frames=90, prompt='Cut', seed=3, cut=True, memory='scene'),
            ])))
            entries = {1: e1, 2: e2}
            seq = nodes.SequenceRef('test', folder, 2, e1, None, None)

            # Case A: seam matches opening framing -> picks offset 0 (not exit tail 15).
            info_cont = protection.source_info(doc, 1, entries, lambda i, e: True, (), 0)
            carried_open = root_video[:, :, :12].clone()
            seg_open = nodes.SegmentPlan(seq, 39, 0, 124, (8, 8), carried_open, None, protection_source=info_cont)
            anc_open, off_open = protection.load_anchor_clip(seg_open)
            self.assertEqual(off_open, 0)
            self.assertEqual(anc_open.shape[2], protection.TAIL_ANCHOR_TOKENS)

            # Case B: seam matches exit tail framing -> picks exit tail offset 15.
            carried_exit = root_video[:, :, -12:].clone()
            seg_exit = nodes.SegmentPlan(seq, 39, 0, 124, (8, 8), carried_exit, None, protection_source=info_cont)
            anc_exit, off_exit = protection.load_anchor_clip(seg_exit)
            self.assertEqual(off_exit, 27 - protection.TAIL_ANCHOR_TOKENS)
            self.assertTrue(torch.equal(anc_exit, root_video[:, :, off_exit:]))

            # Case C: degenerate constant zero carried_video -> deterministic fallback to exit tail.
            seg_zero = nodes.SegmentPlan(seq, 39, 0, 124, (8, 8), torch.zeros(1, 24, 12, 8, 8), None,
                                         protection_source=info_cont)
            _, off_zero = protection.load_anchor_clip(seg_zero)
            self.assertEqual(off_zero, 27 - protection.TAIL_ANCHOR_TOKENS)

            # Case D: cut_memory (same_shot=False) -> keeps full played root (27 tokens, offset 0).
            info_cut = protection.source_info(doc, 2, entries, lambda i, e: True, (), 0)
            seg_cut = nodes.SegmentPlan(seq, 0, 0, 90, (8, 8), None, None, protection_source=info_cut)
            anc_cut, off_cut = protection.load_anchor_clip(seg_cut)
            self.assertEqual(off_cut, 0)
            self.assertEqual(anc_cut.shape[2], 27)

            # Case E: malformed 5D carried_video with T == 0 -> safe fallback to exit tail (never RuntimeError).
            seg_empty = nodes.SegmentPlan(seq, 39, 0, 124, (8, 8), torch.zeros(1, 24, 0, 8, 8), None,
                                          protection_source=info_cont)
            anc_empty, off_empty = protection.load_anchor_clip(seg_empty)
            self.assertEqual(off_empty, 27 - protection.TAIL_ANCHOR_TOKENS)
            self.assertEqual(anc_empty.shape[2], protection.TAIL_ANCHOR_TOKENS)


def _latent_from_rgb_map(rgb_map):
    """Build a [1, 24, T, H, W] latent whose linear RGB projection equals `rgb_map` ([1, 3, T, H, W])."""
    a = protection._H3_LATENT_RGB_FACTORS  # [24, 3]
    bias = protection._H3_LATENT_RGB_BIAS.view(1, 3, 1, 1, 1)
    pinv_exact = torch.linalg.pinv(a)  # [3, 24], satisfies pinv_exact @ a == I_3
    return torch.einsum('bdthw,dc->bcthw', rgb_map - bias, pinv_exact)


class PhotometricSubspaceTest(unittest.TestCase):
    def test_photometric_anchor_leaves_21_orthogonal_channels_strictly_untouched(self):
        torch.manual_seed(301)
        u_full, _, _ = torch.linalg.svd(protection._H3_LATENT_RGB_FACTORS, full_matrices=True)
        u_perp = u_full[:, 3:]  # [24, 21] orthonormal basis for ker(A^T)

        # Build latent with bright + dark halves plus rich 21D orthogonal geometry content.
        rgb = torch.zeros(1, 3, 4, 8, 8)
        rgb[:, :, :, :4, :] = -0.85  # crushed dark half (y < -0.50)
        rgb[:, :, :, 4:, :] = 0.40   # bright half
        x_base = _latent_from_rgb_map(rgb)
        ortho_noise = torch.einsum('bthwk,ck->bcthw', torch.randn(1, 4, 8, 8, 21) * 0.6, u_perp)
        x = x_base + ortho_noise

        root_mid = torch.tensor([-0.10, -0.10, -0.10])
        root_y15 = torch.tensor([-0.60])
        out = protection._apply_rgb_photometric_anchor(x, root_mid, root_y15, alpha=0.8)

        # RGB subspace actually shifted, while all 21 orthogonal channels changed by 0.0 (< 1e-5).
        delta = out - x
        self.assertGreater(delta.abs().max().item(), 0.05)
        ortho_delta = torch.einsum('bcthw,ck->bthwk', delta, u_perp)
        self.assertLess(ortho_delta.abs().max().item(), 1e-5)

        # bfloat16 dtype preserved through _stabilize_video(..., photometric=True).
        anc_rgb = torch.zeros(1, 3, 10, 8, 8)
        anc_rgb[:, :, :, :4, :] = -0.60
        anc_rgb[:, :, :, 4:, :] = 0.52
        anc = _latent_from_rgb_map(anc_rgb) + torch.randn(1, 24, 10, 8, 8) * 0.05
        stats = protection.compute_phase_stats(anc, abs_offset=0)
        x_bf16 = x.to(torch.bfloat16)
        out_bf16 = protection._stabilize_video(x_bf16, stats, abs_offset=0, strength=0.70,
                                               match_mean=False, photometric=True)
        self.assertEqual(out_bf16.dtype, torch.bfloat16)

    def test_midtone_anchor_post_step5_shadow_floor_and_no_double_lift(self):
        # 3-band tone distribution (16x8 = 128 px): 18.75% shadows (-0.65), 62.5% midtones (+0.05), 18.75% highlights (+0.55).
        root_rgb = torch.full((1, 3, 4, 16, 8), 0.05)
        root_rgb[:, :, :, :3, :] = -0.65
        root_rgb[:, :, :, 13:, :] = 0.55
        root_lat = _latent_from_rgb_map(root_rgb)
        root_mid, root_y15, _ = protection._compute_rgb_photometric_stats(root_lat)

        # Case A: uniform darkening by -0.06 (<= max_rgb_step=0.12) at alpha=1.0:
        # Step 5 restores both rgb_mid and y_p15 back to root, so Step 6 MUST NOT double-lift!
        dark_uniform = _latent_from_rgb_map(root_rgb - 0.06)
        out_with_y15 = protection._apply_rgb_photometric_anchor(dark_uniform, root_mid, root_y15, alpha=1.0)
        out_no_y15 = protection._apply_rgb_photometric_anchor(dark_uniform, root_mid, None, alpha=1.0)
        self.assertTrue(torch.allclose(out_with_y15, out_no_y15, atol=1e-5))
        mid_after, _, _ = protection._compute_rgb_photometric_stats(out_with_y15)
        self.assertGreater(mid_after.mean().item(), 0.03)

        # Case B: true shadow crush (midtones/highlights stay constant, dark <p20 band sinks to -0.90 < -0.50):
        # Step 6 lifts dark band while leaving midtone/bright pixels (y >= -0.50) strictly untouched!
        crushed_rgb = root_rgb.clone()
        crushed_rgb[:, :, :, :3, :] = -0.90
        crushed_lat = _latent_from_rgb_map(crushed_rgb)
        out_crushed = protection._apply_rgb_photometric_anchor(crushed_lat, root_mid, root_y15, alpha=0.8)
        self.assertTrue(torch.allclose(out_crushed[:, :, :, 3:, :], crushed_lat[:, :, :, 3:, :], atol=1e-5))
        _, y15_before, _ = protection._compute_rgb_photometric_stats(crushed_lat)
        _, y15_after, _ = protection._compute_rgb_photometric_stats(out_crushed)
        self.assertGreater(y15_after.item(), y15_before.item() + 0.01)

        # Case C: brighter shadows (dark band rises to -0.35, midtones unchanged): shadow floor never pulls down.
        bright_rgb = root_rgb.clone()
        bright_rgb[:, :, :, :3, :] = -0.35
        bright_lat = _latent_from_rgb_map(bright_rgb)
        out_bright = protection._apply_rgb_photometric_anchor(bright_lat, root_mid, root_y15, alpha=0.8)
        self.assertTrue(torch.allclose(out_bright, bright_lat, atol=1e-5))

    def test_midtone_luminance_and_chroma_shift_corrected_with_constant_p95(self):
        # 10% shadows (-0.70), 80% midtones (0.00), 10% highlights (+0.75) over 10x8 spatial grid.
        root_rgb = torch.zeros(1, 3, 4, 10, 8)
        root_rgb[:, :, :, :1, :] = -0.70
        root_rgb[:, :, :, 9:, :] = 0.75
        root_lat = _latent_from_rgb_map(root_rgb)
        root_mid, root_y15, _ = protection._compute_rgb_photometric_stats(root_lat)

        # Shift midtone luminance (-0.08) and chroma (warm tint: R+0.02, G-0.01, B-0.04) while p95 stays at +0.75.
        shifted_rgb = root_rgb.clone()
        shifted_rgb[:, 0, :, 1:9, :] = -0.06
        shifted_rgb[:, 1, :, 1:9, :] = -0.09
        shifted_rgb[:, 2, :, 1:9, :] = -0.12
        shifted_lat = _latent_from_rgb_map(shifted_rgb)
        mid_before, _, _ = protection._compute_rgb_photometric_stats(shifted_lat)

        out = protection._apply_rgb_photometric_anchor(shifted_lat, root_mid, root_y15, alpha=1.0)
        mid_after, _, _ = protection._compute_rgb_photometric_stats(out)
        # Error against root_mid drops sharply across all 3 RGB channels (both luminance and chroma).
        err_before = (mid_before - root_mid).abs()
        err_after = (mid_after - root_mid).abs()
        self.assertTrue(bool((err_after < err_before * 0.15).all()))
        # Shift is spatially uniform across (H, W).
        delta = out - shifted_lat
        self.assertLess((delta - delta[:, :, :, :1, :1]).abs().max().item(), 1e-5)

    def test_window_highlight_rise_leaves_midtone_shift_unchanged(self):
        # 10% shadows (-0.65), 80% interior midtone wall (0.00), 10% bright window (+0.45 -> +0.95).
        root_rgb = torch.zeros(1, 3, 4, 10, 8)
        root_rgb[:, :, :, :1, :] = -0.65
        root_rgb[:, :, :, 9:, :] = 0.45
        root_lat = _latent_from_rgb_map(root_rgb)
        root_mid, root_y15, _ = protection._compute_rgb_photometric_stats(root_lat)

        # Raising top-10% window pixels while wall stays at root_mid -> zero shift (no wall darkening).
        window_rgb = root_rgb.clone()
        window_rgb[:, :, :, 9:, :] = 0.95
        window_lat = _latent_from_rgb_map(window_rgb)
        out_window = protection._apply_rgb_photometric_anchor(window_lat, root_mid, root_y15, alpha=1.0)
        self.assertTrue(torch.allclose(out_window, window_lat, atol=1e-5))

        # With a small midtone drift (-0.05), raising top-10% window pixels leaves the applied shift identical.
        drift_base = root_rgb.clone()
        drift_base[:, :, :, 1:9, :] = -0.05
        drift_window = drift_base.clone()
        drift_window[:, :, :, 9:, :] = 0.95
        lat_base = _latent_from_rgb_map(drift_base)
        lat_win = _latent_from_rgb_map(drift_window)
        delta_base = protection._apply_rgb_photometric_anchor(lat_base, root_mid, root_y15, alpha=0.8) - lat_base
        delta_win = protection._apply_rgb_photometric_anchor(lat_win, root_mid, root_y15, alpha=0.8) - lat_win
        self.assertTrue(torch.allclose(delta_win, delta_base, atol=1e-5))

    def test_same_shot_photometric_cosine_feathers_midtone_and_shadow_with_end_fade(self):
        # 3-band tone distribution: 18.75% shadows, 62.5% midtones, 18.75% highlights.
        def make_clip(t_len, shadow_v, mid_v, hi_v):
            rgb = torch.full((1, 3, t_len, 16, 8), mid_v)
            rgb[:, :, :, :3, :] = shadow_v
            rgb[:, :, :, 13:, :] = hi_v
            return _latent_from_rgb_map(rgb)

        # Root is brighter in midtones (+0.10 vs 0.00) and shadows (-0.55 vs -0.75) than carried tail.
        root_lat = make_clip(12, shadow_v=-0.55, mid_v=0.10, hi_v=0.55)
        tail_lat = make_clip(12, shadow_v=-0.75, mid_v=0.00, hi_v=0.55)
        root_stats = protection.compute_phase_stats(root_lat, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(tail_lat)

        # Generated clip (14 tokens) starts at tail tone; seam_feather=8, seam_ramp=2, end_ramp=0.
        gen = make_clip(14, shadow_v=-0.75, mid_v=0.00, hi_v=0.55)
        out = protection._stabilize_video(
            gen, root_stats, abs_offset=0, strength=1.0, match_mean=False, photometric=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=0)

        # Per-token midtone rises monotonically via cosine feather from tail_mid (0.00 at idx=0)
        # to soft-clamped far_mid (~0.082 at idx>=8).
        tok_mids = [protection._compute_rgb_photometric_stats(out[:, :, k:k + 1])[0].mean().item() for k in range(14)]
        self.assertAlmostEqual(tok_mids[0], 0.0, delta=0.005)
        self.assertGreater(tok_mids[4], tok_mids[1] + 0.015)
        self.assertGreater(tok_mids[8], tok_mids[4] + 0.015)
        self.assertAlmostEqual(tok_mids[8], tok_mids[12], delta=0.005)

        # Verify soft-clamp bounds large root delta (root_mid=+0.45 -> far_mid capped < PHOTO_MAX_RGB_STEP).
        far_root_lat = make_clip(12, shadow_v=-0.45, mid_v=0.45, hi_v=0.75)
        far_root_stats = protection.compute_phase_stats(far_root_lat, abs_offset=0)
        out_clamped = protection._stabilize_video(
            gen, far_root_stats, abs_offset=0, strength=1.0, match_mean=False, photometric=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=0)
        far_tok_mid = protection._compute_rgb_photometric_stats(out_clamped[:, :, 10:11])[0].mean().item()
        self.assertGreater(far_tok_mid, 0.07)
        self.assertLess(far_tok_mid, protection.PHOTO_MAX_RGB_STEP + 0.01)

        # Verify y_p15 shadow floor also cosine-feathers from tail_y15 to far_y15 (no lift at idx=0, lift at idx>=8).
        gen_crush = make_clip(14, shadow_v=-0.85, mid_v=0.00, hi_v=0.55)
        out_crush = protection._stabilize_video(
            gen_crush, root_stats, abs_offset=0, strength=1.0, match_mean=False, photometric=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=0)
        y15_tok0 = protection._compute_rgb_photometric_stats(out_crush[:, :, 0:1])[1].item()
        y15_tok10 = protection._compute_rgb_photometric_stats(out_crush[:, :, 10:11])[1].item()
        self.assertGreater(y15_tok10, y15_tok0 + 0.03)

        # Verify end_fade is used instead of 2-token detail_ramp when tail_stats is present:
        # at idx=0, a drifted token (-0.06 vs tail 0.00) receives full pull (not damped to 1/3 by detail_ramp),
        # while with end_ramp=2 the final token (idx=13) fades smoothly toward gen.
        gen_drift = make_clip(14, shadow_v=-0.75, mid_v=-0.06, hi_v=0.55)
        out_no_end = protection._stabilize_video(
            gen_drift, root_stats, abs_offset=0, strength=1.0, match_mean=False, photometric=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=0)
        out_with_end = protection._stabilize_video(
            gen_drift, root_stats, abs_offset=0, strength=1.0, match_mean=False, photometric=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=2)
        tok0_mid = protection._compute_rgb_photometric_stats(out_no_end[:, :, 0:1])[0].mean().item()
        self.assertAlmostEqual(tok0_mid, 0.0, delta=0.015)
        last_no_end = protection._compute_rgb_photometric_stats(out_no_end[:, :, 13:14])[0].mean().item()
        last_with_end = protection._compute_rgb_photometric_stats(out_with_end[:, :, 13:14])[0].mean().item()
        self.assertLess(last_with_end, last_no_end - 0.03)

    def test_scene_cut_gate_and_flat_frame_bypass(self):
        base_rgb = torch.zeros(1, 3, 2, 8, 8)
        base_rgb[:, :, :, :4, :] = -0.40
        base_rgb[:, :, :, 4:, :] = 0.30
        x = _latent_from_rgb_map(base_rgb)
        curr_p95, _, _ = protection._compute_rgb_photometric_stats(x)

        # ||d_rgb|| = 0.15 (<= 0.22) -> gate = 1.0
        d_small = torch.tensor([0.15, 0.0, 0.0])
        out_small = protection._apply_rgb_photometric_anchor(x, curr_p95 + d_small, None, alpha=1.0)
        # ||d_rgb|| = 0.32 (midpoint of [0.22, 0.42]) -> gate = 0.5; step is clamped to 0.12 * 0.5 = 0.06
        d_mid = torch.tensor([0.32, 0.0, 0.0])
        out_mid = protection._apply_rgb_photometric_anchor(x, curr_p95 + d_mid, None, alpha=1.0)
        shift_small = (out_small - x).norm().item()
        shift_mid = (out_mid - x).norm().item()
        self.assertGreater(shift_small, 0.05)
        self.assertAlmostEqual(shift_mid / shift_small, 0.5, places=2)

        # ||d_rgb|| = 0.50 (>= 0.42) -> strict no-op
        d_cut = torch.tensor([0.50, 0.0, 0.0])
        out_cut = protection._apply_rgb_photometric_anchor(x, curr_p95 + d_cut, None, alpha=1.0)
        self.assertTrue(torch.equal(out_cut, x))

        # Flat degenerate tensor (rgb_std < 0.10) -> strict no-op
        flat_x = _latent_from_rgb_map(torch.full((1, 3, 2, 8, 8), 0.1))
        out_flat = protection._apply_rgb_photometric_anchor(flat_x, curr_p95 + d_small, None, alpha=1.0)
        self.assertTrue(torch.equal(out_flat, flat_x))

    def test_photometric_mode_end_to_end_continuation_post_cut_cut_memory_and_ending_fade(self):
        torch.manual_seed(304)
        latent, segment, front = carried(ending=True)
        prepared, originals = protection.prepare_latent(latent, segment, front)
        anc_rgb = torch.zeros(1, 3, 12, 4, 4)
        anc_rgb[:, :, :, :2, :] = -0.50
        anc_rgb[:, :, :, 2:, :] = 0.45
        anchor = _latent_from_rgb_map(anc_rgb)

        # (a) same_shot=True continuation with ending_video + cond_video_latents visual-memory ref
        kf_t = torch.randn(1, 24, 1, 4, 4)
        user_t = torch.randn(1, 24, 5, 4, 4)
        mem_rgb = torch.zeros(1, 3, 5, 4, 4)
        mem_rgb[:, :, :, :2, :] = -0.60
        mem_rgb[:, :, :, 2:, :] = 0.35
        mem_t = _latent_from_rgb_map(mem_rgb)
        payload = {
            'keyframes': [{'latent': kf_t}],
            'refs': [
                {'kind': 'video', 'latent': user_t},
                {'kind': 'video', 'latent': mem_t, 'h3c_memory': True},
            ],
            'cond_video_latents': [kf_t, user_t, mem_t],
        }
        base = patcher()
        with mock.patch.object(protection, '_current_source'):
            model, receipt = protection.patch_model(
                base, prepared, segment, originals, None,
                dict(method=protection.METHOD, source_stamp=[1, 2]),
                anchor_video=anchor, anchor_offset=0, strength=0.70, mode='photometric')
            outputs, guider = run(model, prepared, steps=3, payload=payload)
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.descriptor['protection_mode'], 'photometric')
        for out in outputs:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], originals))
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, -7:], segment.ending_video))
        seen = guider.seen_payloads[0]['cond_video_latents']
        self.assertTrue(torch.equal(seen[0], kf_t))
        self.assertTrue(torch.equal(seen[1], user_t))
        self.assertFalse(torch.equal(seen[2], mem_t))

        # (b) same_shot=False post-cut continuation uses tail_stats photometric target (not distant root).
        tail_rgb = torch.zeros(1, 3, 12, 4, 4)
        tail_rgb[:, :, :, :2, :] = -0.30
        tail_rgb[:, :, :, 2:, :] = 0.25
        tail_stats = protection.compute_carried_tail_stats(_latent_from_rgb_map(tail_rgb))
        root_stats = protection.compute_phase_stats(_latent_from_rgb_map(anc_rgb + 0.15), abs_offset=0)
        gen = _latent_from_rgb_map(tail_rgb - 0.08)
        out_post_cut = protection._stabilize_video(
            gen, root_stats, abs_offset=12, strength=1.0, match_mean=False, photometric=True,
            tail_stats=tail_stats, same_shot=False)
        mid_post_cut, _, _ = protection._compute_rgb_photometric_stats(out_post_cut)
        self.assertLess(abs(mid_post_cut.mean().item() - (-0.025)), 0.04)

        # (c) cut_memory (originals is None) completes cleanly in photometric mode.
        tokens = timing.tokens_for_frames(90)
        cm_latent = dict(samples=NestedTensor((torch.randn(1, 24, tokens, 4, 4),
                                               torch.randn(1, 32, 2, timing.ticks_for_frames(90)))))
        cm_plan = nodes.SegmentPlan(None, 0, 0, 90, (4, 4), None, None,
                                    protection_source=dict(status='ready', mode='cut_memory', context_noise=False))
        cm_prep, cm_orig = protection.prepare_latent(cm_latent, cm_plan)
        with mock.patch.object(protection, '_current_source'):
            cm_model, cm_receipt = protection.patch_model(
                base, cm_prep, cm_plan, cm_orig, None,
                dict(method=protection.METHOD, mode='cut_memory', source_stamp=[1, 2]),
                anchor_video=anchor, anchor_offset=0, strength=0.70, mode='photometric')
            run(cm_model, cm_prep, steps=2)
        self.assertTrue(cm_receipt.complete)
        self.assertEqual(cm_receipt.descriptor['protection_mode'], 'photometric')


class TailNoiseAugTest(unittest.TestCase):
    def test_tail_noise_aug_schedule_taper_mean_cap_and_single_step(self):
        sched = protection.tail_noise_aug_schedule(12, 0.08)
        self.assertEqual(tuple(sched.shape), (12,))
        self.assertAlmostEqual(sched[0].item(), 0.08 * 1.80, places=5)
        self.assertAlmostEqual(sched[-1].item(), 0.08 * 0.20, places=5)
        self.assertAlmostEqual(sched.mean().item(), 0.08, places=5)
        for i in range(11):
            self.assertGreater(sched[i].item(), sched[i + 1].item())

        capped = protection.tail_noise_aug_schedule(12, 0.30)
        self.assertAlmostEqual(capped[0].item(), protection.TAIL_NOISE_STEP_CAP, places=5)

        single = protection.tail_noise_aug_schedule(1, 0.08)
        self.assertEqual(tuple(single.shape), (1,))
        self.assertAlmostEqual(single[0].item(), 0.08, places=5)

    def test_diffusion_model_wrapper_honest_mask_real_seed_cfg_reuse_and_zero_carry_err(self):
        import comfy.utils
        from comfy_extras.nodes_custom_sampler import SamplerCustomAdvanced
        from tests.python.test_protection_sampling import CpuGuider

        def run_with_tiny_model(seed_val, dtype=torch.float32):
            torch.manual_seed(401)
            latent, segment, front = carried(ending=True, dtype=dtype)
            prepared, originals = protection.prepare_latent(latent, segment, front)
            base = tiny_patcher()
            dm = base.model.diffusion_model
            dm_dtype = next(dm.parameters()).dtype
            if dtype != dm_dtype:
                dm.to(dtype=dtype)
            seen_inside = []
            outer_vels = []

            orig_inner = dm._forward

            def spy_inner(x, timestep, context, transformer_options={}, minimax_payload=None,
                          denoise_mask=None, audio_denoise_mask=None, **kwargs):
                seen_inside.append((
                    float(timestep.flatten()[0].item()) / 1000.0,
                    x[0].detach().clone(),
                    denoise_mask.detach().clone() if denoise_mask is not None else None,
                    audio_denoise_mask.detach().clone() if audio_denoise_mask is not None else None,
                ))
                return orig_inner(x, timestep, context, transformer_options, minimax_payload=minimax_payload,
                                  denoise_mask=denoise_mask, audio_denoise_mask=audio_denoise_mask, **kwargs)

            with mock.patch.object(protection, '_current_source'):
                model, receipt = protection.patch_model(
                    base, prepared, segment, originals, None,
                    dict(method=protection.METHOD, source_stamp=[1, 2]),
                    tail_noise_aug=0.10)

            text = torch.randn(1, 5, 64, dtype=dtype)
            sigmas = torch.tensor([1.0, 0.5, 0.25, 0.0])

            def custom_predict(xx, tt, **c):
                v, a = comfy.utils.unpack_latents(xx, c['latent_shapes'])
                topts = dict(model.model_options.get('transformer_options') or {})
                topts.update(c.get('transformer_options') or {})
                audio_m = torch.ones((1, 1, 2, a.shape[-1]), dtype=torch.float32)
                out_v, out_a = dm.forward(
                    [v.to(dtype), a.to(dtype)], tt * 1000.0, text,
                    transformer_options=topts, denoise_mask=c.get('denoise_mask'),
                    audio_denoise_mask=audio_m)
                outer_vels.append(out_v.detach().clone())
                return comfy.utils.pack_latents((out_v.to(v.dtype), out_a.to(a.dtype)))[0]

            guider = CpuGuider(model)
            guider.set_cfg(1.0)
            guider.custom_predict = custom_predict
            noise = types.SimpleNamespace(
                seed=seed_val,
                generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]))

            with mock.patch.object(dm, '_forward', side_effect=spy_inner), \
                    mock.patch.object(protection, '_current_source'), \
                    mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                result = SamplerCustomAdvanced.execute(noise, guider, object(), sigmas, prepared)
            return result.args, receipt, originals, segment, seen_inside, outer_vels, base

        outputs42, receipt42, orig42, seg42, seen42, vels42, base42 = run_with_tiny_model(42)
        self.assertTrue(receipt42.complete)
        self.assertGreater(receipt42.tail_noise_calls, 0)
        self.assertEqual(receipt42.descriptor['tail_noise_aug'], 0.10)
        # Base model never mutated.
        self.assertNotIn('wrappers', base42.model_options.get('transformer_options', {}))
        self.assertEqual(base42.wrappers, {})

        # Outer MiniMaxH3Model.forward zeroes velocity on carried prefix [:12] via outer denoise_mask.
        for vel in vels42:
            self.assertTrue(bool((vel[:, :, :12] == 0).all()))
        # Final normal & denoised outputs preserve carried prefix and frozen ending bit-identically.
        for out in outputs42:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], orig42))
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, -7:], seg42.ending_video))

        # Inside _forward at step 0 (CpuGuider calls predict twice per sigma -> same noise for CFG pair!):
        sigma0, vx0_a, mask0_a, amask0_a = seen42[0]
        sigma0_b, vx0_b, mask0_b, _ = seen42[1]
        self.assertAlmostEqual(sigma0, 1.0, places=4)
        self.assertAlmostEqual(sigma0_b, 1.0, places=4)
        self.assertTrue(torch.equal(vx0_a[:, :, :12], vx0_b[:, :, :12]))  # same seed + sigma -> identical CFG noise
        self.assertFalse(torch.equal(vx0_a[:, :, :12], orig42))           # prefix actually augmented
        self.assertTrue(torch.equal(vx0_a[:, :, -7:], seg42.ending_video))  # ending untouched
        self.assertTrue(bool((amask0_a == 1.0).all()))                    # audio mask untouched

        # Honest per-row denoise_mask inside _forward equals eff_sigma_t / sigma_v.
        expected_sigma = protection.tail_noise_aug_schedule(12, 0.10).clamp(max=sigma0)
        expected_mask = (expected_sigma / sigma0).clamp(max=1.0).view(1, 1, 12, 1, 1).expand_as(mask0_a[:, :, :12])
        self.assertTrue(torch.allclose(mask0_a[:, :, :12], expected_mask, atol=1e-5))
        self.assertTrue(bool((mask0_a[:, :, -7:] == 0.0).all()))

        # Step 1 (sigma=0.5) receives independent noise from step 0 (sigma=1.0).
        sigma1, vx1, _, _ = seen42[2]
        self.assertAlmostEqual(sigma1, 0.5, places=4)
        self.assertFalse(torch.allclose(vx1[:, :, :12], vx0_a[:, :, :12], atol=1e-3))

        # Different sampler seed (99 vs 42) produces different prefix noise at identical sigma.
        _, _, _, _, seen99, _, _ = run_with_tiny_model(99)
        self.assertFalse(torch.allclose(seen99[0][1][:, :, :12], vx0_a[:, :, :12], atol=1e-3))

        # bfloat16 preserves dtype cleanly in _apply_tail_noise_aug (both video_x and denoise_mask).
        vx_bf16 = orig42.to(torch.bfloat16)
        mask_bf16 = torch.zeros((1, 1, 12, 4, 4), dtype=torch.bfloat16)
        v_mod_bf16, m_mod_bf16, applied_bf16 = protection._apply_tail_noise_aug(
            vx_bf16, mask_bf16, orig42.float(), 12, 0.5, 0.10, 42, {})
        self.assertTrue(applied_bf16)
        self.assertEqual(v_mod_bf16.dtype, torch.bfloat16)
        self.assertEqual(m_mod_bf16.dtype, torch.bfloat16)

        # Odd latent spatial dims (5x7, padded internally to 6x8 by MiniMaxH3Model._forward) stay safe across LP1/LP2/LP3/LP4.
        g_odd = torch.Generator().manual_seed(77)
        odd_lat = torch.randn((1, 24, 15, 5, 7), generator=g_odd)
        odd_stats = protection.compute_phase_stats(odd_lat, abs_offset=0)
        odd_out_full = protection._stabilize_video(odd_lat + 0.3, odd_stats, abs_offset=0, strength=0.70, match_mean=True, photometric=False)
        odd_out_photo = protection._stabilize_video(odd_lat + 0.3, odd_stats, abs_offset=0, strength=0.70, match_mean=False, photometric=True)
        self.assertEqual(tuple(odd_out_full.shape), (1, 24, 15, 5, 7))
        self.assertEqual(tuple(odd_out_photo.shape), (1, 24, 15, 5, 7))
        self.assertTrue(bool(torch.isfinite(odd_out_full).all()))
        self.assertTrue(bool(torch.isfinite(odd_out_photo).all()))

        odd_mask = torch.zeros((1, 1, 15, 5, 7), dtype=torch.float32)
        odd_mask[:, :, 6:] = 1.0
        v_odd_mod, m_odd_mod, odd_applied = protection._apply_tail_noise_aug(
            odd_lat.clone(), odd_mask, odd_lat[:, :, :6], 6, 0.5, 0.10, 42, {})
        self.assertTrue(odd_applied)
        self.assertEqual(tuple(v_odd_mod.shape), (1, 24, 15, 5, 7))
        self.assertEqual(tuple(m_odd_mod.shape), (1, 1, 15, 5, 7))

        # bfloat16 21-dim orthogonal subspace invariance (< 1e-3) on _apply_rgb_photometric_anchor.
        A = protection._H3_LATENT_RGB_FACTORS
        q_full, _ = torch.linalg.qr(A, mode='complete')
        u_perp = q_full[:, 3:]
        bf_in = (torch.randn((1, 24, 6, 8, 8), generator=torch.Generator().manual_seed(123)) * 1.2).to(torch.bfloat16)
        root_p95, root_yp15, _ = protection._compute_rgb_photometric_stats(bf_in.float() + 0.4)
        bf_out = protection._apply_rgb_photometric_anchor(bf_in, root_p95, root_yp15, 0.70)
        self.assertEqual(bf_out.dtype, torch.bfloat16)
        bf_delta = (bf_out.float() - bf_in.float()).permute(0, 2, 3, 4, 1).reshape(-1, 24)
        self.assertLess(float((bf_delta @ u_perp).abs().max().item()), 1e-3)

    def test_tail_noise_validation_cut_memory_skip_ending_and_failure_cleanup(self):
        latent, segment, front = carried(ending=True)
        prepared, originals = protection.prepare_latent(latent, segment, front)
        base = patcher()

        for bad in (-0.01, 0.35, float('nan'), float('inf')):
            with self.assertRaisesRegex(ValueError, 'tail_noise_aug'):
                protection.patch_model(base, prepared, segment, originals, front,
                                       dict(method=protection.METHOD, source_stamp=[1, 2]),
                                       tail_noise_aug=bad)

        # Synthetic CpuGuider bypasses DIFFUSION_MODEL wrapper -> succeeds and truthfully records 0.0.
        with mock.patch.object(protection, '_current_source'):
            model, receipt = protection.patch_model(
                base, prepared, segment, originals, None,
                dict(method=protection.METHOD, source_stamp=[1, 2]),
                tail_noise_aug=0.08)
            outputs, _ = run(model, prepared, steps=3)
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.tail_noise_calls, 0)
        self.assertEqual(receipt.descriptor['tail_noise_aug'], 0.0)
        for out in outputs:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], originals))
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, -7:], segment.ending_video))

        # Reroll after failure resets tail_noise_calls cleanly.
        receipt.tail_noise_calls = 7
        with mock.patch.object(protection, '_current_source'):
            with self.assertRaises(RuntimeError):
                run(model, prepared, steps=2, fail=True)
        self.assertFalse(receipt.complete)
        self.assertEqual(receipt.tail_noise_calls, 0)

        # cut_memory (originals is None) attaches zero DIFFUSION_MODEL wrappers.
        tokens = timing.tokens_for_frames(90)
        cm_latent = dict(samples=NestedTensor((torch.randn(1, 24, tokens, 4, 4),
                                               torch.randn(1, 32, 2, timing.ticks_for_frames(90)))))
        cm_plan = nodes.SegmentPlan(None, 0, 0, 90, (4, 4), None, None,
                                    protection_source=dict(status='ready', mode='cut_memory', context_noise=False))
        cm_prep, cm_orig = protection.prepare_latent(cm_latent, cm_plan)
        with mock.patch.object(protection, '_current_source'):
            cm_model, cm_receipt = protection.patch_model(
                base, cm_prep, cm_plan, cm_orig, None,
                dict(method=protection.METHOD, mode='cut_memory', source_stamp=[1, 2]),
                tail_noise_aug=0.08)
            run(cm_model, cm_prep, steps=2)
        dm_wrappers = (cm_model.model_options.get('transformer_options') or {}).get('wrappers', {}).get('diffusion_model', {})
        self.assertFalse(dm_wrappers)
        self.assertEqual(cm_receipt.descriptor['tail_noise_aug'], 0.0)


class SymmetricEndingFeatherTest(unittest.TestCase):
    def test_compute_ending_head_stats_respects_phase_parity_and_lengths_1_to_9(self):
        torch.manual_seed(501)
        # Verify every length from 1 to 9 tokens and every phase offset mod 5.
        for length in range(1, 10):
            vid = torch.randn(1, 24, length, 6, 6, dtype=torch.float32) * 0.1
            for k in range(length):
                vid[:, :, k] += float(k + 1) * 1.0
            for gen_end in range(10, 15):
                st = protection.compute_ending_head_stats(vid, abs_offset=gen_end)
                head_len = min(length, protection.CARRIED_TAIL_TOKENS)
                p0 = [k for k in range(head_len) if (gen_end + k) % 5 == 0]
                p1 = [k for k in range(head_len) if (gen_end + k) % 5 != 0]
                exp_p0_idx = p0[0] if p0 else 0
                exp_p1_idx = p1[0] if p1 else 0
                exp_p0 = protection._tensor_stats(vid[:, :, exp_p0_idx:exp_p0_idx + 1])
                exp_p1 = protection._tensor_stats(vid[:, :, exp_p1_idx:exp_p1_idx + 1])
                exp_all = protection._tensor_stats(vid[:, :, :head_len])
                for field_idx in range(len(exp_p0)):
                    if exp_p0[field_idx] is not None:
                        self.assertTrue(torch.allclose(st[0][field_idx], exp_p0[field_idx], atol=1e-5))
                    if exp_p1[field_idx] is not None:
                        self.assertTrue(torch.allclose(st[1][field_idx], exp_p1[field_idx], atol=1e-5))
                    if exp_all[field_idx] is not None:
                        self.assertTrue(torch.allclose(st['all'][field_idx], exp_all[field_idx], atol=1e-5))
                # Tokens beyond the leading 5-token cycle must never influence head stats.
                if length > protection.CARRIED_TAIL_TOKENS:
                    vid_mod = vid.clone()
                    vid_mod[:, :, protection.CARRIED_TAIL_TOKENS:] += 50.0
                    st_mod = protection.compute_ending_head_stats(vid_mod, abs_offset=gen_end)
                    self.assertTrue(torch.allclose(st_mod[0].mean, st[0].mean, atol=1e-6))
                    self.assertTrue(torch.allclose(st_mod[1].mean, st[1].mean, atol=1e-6))
                    self.assertTrue(torch.allclose(st_mod['all'].mean, st['all'].mean, atol=1e-6))

    def test_full_mode_two_sided_feather_converges_smoothly_without_2_token_cliff(self):
        torch.manual_seed(502)
        # Prefix tail is dark (-1.0), anchor is neutral (-0.5), frozen ending is bright (+1.5).
        anchor = torch.randn(1, 24, 15, 6, 6) * 0.2 - 0.5
        carried_tail = torch.randn(1, 24, 12, 6, 6) * 0.2 - 1.0
        ending_head = torch.randn(1, 24, 7, 6, 6) * 0.2 + 1.5
        t = 24
        abs_offset = 12
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(carried_tail)
        end_stats = protection.compute_ending_head_stats(ending_head, abs_offset=abs_offset + t)

        # Flat generated latent at 0.0 so per-token output mean directly reveals the target_mean * mean_ramp curve.
        gen = torch.randn(1, 24, t, 6, 6) * 0.15
        out = protection._stabilize_video(
            gen, stats, abs_offset=abs_offset, strength=1.0, mean_strength=1.0, match_mean=True,
            tail_stats=tail_stats, end_stats=end_stats, same_shot=True,
            seam_feather=protection.SEAM_FEATHER_TOKENS, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS,
            local_mean=True)

        # Opening token converges to tail_mean, closing token converges to end_mean.
        p1_tail = tail_stats[1].mean.mean().item()
        p1_end = end_stats[1].mean.mean().item()
        self.assertLess(abs(out[:, :, 0].mean().item() - p1_tail), 0.15)
        self.assertLess(abs(out[:, :, t - 1].mean().item() - p1_end), 0.15)

        # No 2-token cliff at t-2: closing window tokens rise monotonically toward end_mean.
        p1_closing = [k for k in range(t - protection.SEAM_FEATHER_TOKENS, t) if (abs_offset + k) % 5 != 0]
        closing_means = [out[:, :, k].mean().item() for k in p1_closing]
        for a, b in zip(closing_means, closing_means[1:]):
            self.assertGreater(b, a - 1e-3)
        self.assertGreater(out[:, :, t - 1].mean().item(), out[:, :, t - 2].mean().item())
        self.assertGreater(out[:, :, t - 2].mean().item(), out[:, :, t - 3].mean().item())

        # detail_ramp still tapers std damping over end_ramp at the closing seam.
        gen_hot = torch.randn(1, 24, t, 6, 6) * 2.0
        out_hot = protection._stabilize_video(
            gen_hot, stats, abs_offset=abs_offset, strength=1.0, mean_strength=1.0, match_mean=False,
            tail_stats=tail_stats, end_stats=end_stats, same_shot=True,
            seam_feather=protection.SEAM_FEATHER_TOKENS, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS,
            local_mean=True)
        # At t-1 (dist_end=0, end_fade=1/3) std is damped less than at t-3 (dist_end=2, end_fade=1.0).
        self.assertGreater(out_hot[:, :, t - 1].std().item(), out_hot[:, :, t - 3].std().item())

    def test_short_span_and_post_cut_bridge_monotonically_with_no_overshoot(self):
        torch.manual_seed(503)
        # Put anchor far outside [tail, end] (+5.0) to prove short spans and post-cut never overshoot toward anchor.
        anchor = torch.full((1, 24, 10, 6, 6), 5.0) + torch.randn(1, 24, 10, 6, 6) * 0.2
        tail_vid = torch.full((1, 24, 10, 6, 6), -1.0) + torch.randn(1, 24, 10, 6, 6) * 0.05
        end_vid = torch.full((1, 24, 6, 6, 6), 1.0) + torch.randn(1, 24, 6, 6, 6) * 0.05
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(tail_vid)

        for t, same_shot in ((1, True), (2, True), (10, True), (22, False)):
            abs_offset = 10
            end_stats = protection.compute_ending_head_stats(end_vid, abs_offset=abs_offset + t)
            gen = torch.zeros(1, 24, t, 6, 6)
            out = protection._stabilize_video(
                gen, stats, abs_offset=abs_offset, strength=1.0, mean_strength=1.0, match_mean=True,
                tail_stats=tail_stats, end_stats=end_stats, same_shot=same_shot,
                seam_feather=protection.SEAM_FEATHER_TOKENS, end_feather=protection.SEAM_FEATHER_TOKENS,
                seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS,
                local_mean=True)
            self.assertTrue(bool(torch.isfinite(out).all()))
            lo = min(tail_stats[0].mean.mean().item(), tail_stats[1].mean.mean().item()) - 0.1
            hi = max(end_stats[0].mean.mean().item(), end_stats[1].mean.mean().item()) + 0.1
            means = [out[:, :, k].mean().item() for k in range(t)]
            for m in means:
                self.assertGreaterEqual(m, lo)
                self.assertLessEqual(m, hi)
            if t == 1:
                self.assertLess(abs(means[0]), 0.15)
            else:
                self.assertLess(abs(means[0] - tail_stats[0].mean.mean().item()), 0.15)
                end_phase = 0 if (abs_offset + t - 1) % 5 == 0 else 1
                self.assertLess(abs(means[-1] - end_stats[end_phase].mean.mean().item()), 0.15)
                p1_idx = [k for k in range(t) if (abs_offset + k) % 5 != 0]
                p1_means = [means[k] for k in p1_idx]
                for a, b in zip(p1_means, p1_means[1:]):
                    self.assertGreaterEqual(b, a - 1e-4)

    def test_photometric_mode_feathers_toward_ending_targets_and_preserves_orthogonal_subspace(self):
        torch.manual_seed(504)
        u_full, _, _ = torch.linalg.svd(protection._H3_LATENT_RGB_FACTORS, full_matrices=True)
        u_perp = u_full[:, 3:]  # [24, 21]

        # 3-band tone distribution (18.75% shadows, 62.5% midtones, 18.75% highlights) so y_p15 tracks shadows
        # and trimmed [p20, p80] rgb_mid tracks midtones independently.
        def make_clip(t_len, shadow_v, mid_v, hi_v):
            rgb = torch.full((1, 3, t_len, 16, 8), mid_v)
            rgb[:, :, :, :3, :] = shadow_v
            rgb[:, :, :, 13:, :] = hi_v
            return rgb

        # Root/prefix has shadows -0.75, midtones 0.00, highlights +0.55.
        # Ending is brighter within the [0.22, 0.42] photometric gate: shadows -0.45, midtones +0.12, highlights +0.55.
        root_rgb = make_clip(10, shadow_v=-0.75, mid_v=0.00, hi_v=0.55)
        end_rgb = make_clip(6, shadow_v=-0.45, mid_v=0.12, hi_v=0.55)

        t = 18
        abs_offset = 12
        stats = protection.compute_phase_stats(_latent_from_rgb_map(root_rgb), abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(_latent_from_rgb_map(root_rgb))
        end_stats = protection.compute_ending_head_stats(_latent_from_rgb_map(end_rgb), abs_offset=abs_offset + t)

        # Generated clip sits near root (-0.75 / 0.00 / +0.55) plus 21D orthogonal geometry content.
        gen_rgb = make_clip(t, shadow_v=-0.75, mid_v=0.00, hi_v=0.55)
        ortho = torch.einsum('bthwk,ck->bcthw', torch.randn(1, t, 16, 8, 21) * 0.5, u_perp)
        gen = _latent_from_rgb_map(gen_rgb) + ortho

        out = protection._stabilize_video(
            gen, stats, abs_offset=abs_offset, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True,
            tail_stats=tail_stats, end_stats=end_stats, same_shot=True,
            seam_feather=protection.SEAM_FEATHER_TOKENS, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS)

        # Interior token stays near root (0.00), while closing token pulls strongly toward ending (+0.12) and lifts shadows.
        mid_int, y15_int, _ = protection._compute_rgb_photometric_stats(out[:, :, 6:7])
        mid_end, y15_end, _ = protection._compute_rgb_photometric_stats(out[:, :, t - 1:t])
        self.assertLess(abs(mid_int.mean().item() - 0.00), 0.02)
        self.assertGreater(mid_end.mean().item(), mid_int.mean().item() + 0.08)
        self.assertGreater(y15_end.item(), y15_int.item() + 0.05)

        # All 21 orthogonal channels remain strictly untouched (< 1e-5).
        ortho_delta = torch.einsum('bcthw,ck->bthwk', out - gen, u_perp)
        self.assertLess(ortho_delta.abs().max().item(), 1e-5)

        # Out-of-gate ending shift (||d_rgb|| > 0.42) is gated off to a no-op at the closing seam.
        cut_end_rgb = make_clip(6, shadow_v=0.10, mid_v=0.60, hi_v=0.95)  # delta = [0.60, 0.60, 0.60], norm ~ 1.04 >> 0.42
        cut_end_stats = protection.compute_ending_head_stats(
            _latent_from_rgb_map(cut_end_rgb), abs_offset=abs_offset + t)
        out_cut = protection._stabilize_video(
            gen, stats, abs_offset=abs_offset, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True,
            tail_stats=tail_stats, end_stats=cut_end_stats, same_shot=True,
            seam_feather=protection.SEAM_FEATHER_TOKENS, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS)
        self.assertTrue(torch.allclose(out_cut[:, :, t - 1:t], gen[:, :, t - 1:t], atol=1e-5))

    def test_photometric_two_sided_seam_feather_and_short_span_bridge(self):
        torch.manual_seed(507)

        def make_clip(t_len, shadow_v, mid_v, hi_v):
            rgb = torch.full((1, 3, t_len, 16, 8), mid_v)
            rgb[:, :, :, :3, :] = shadow_v
            rgb[:, :, :, 13:, :] = hi_v
            return _latent_from_rgb_map(rgb)

        # Distinct opening tail (-0.06), root (+0.04), and closing ending (+0.10) all within gate <= 0.22.
        tail_lat = make_clip(12, shadow_v=-0.75, mid_v=-0.06, hi_v=0.55)
        root_lat = make_clip(12, shadow_v=-0.60, mid_v=0.04, hi_v=0.55)
        end_lat = make_clip(6, shadow_v=-0.45, mid_v=0.10, hi_v=0.55)
        tail_stats = protection.compute_carried_tail_stats(tail_lat)
        root_stats = protection.compute_phase_stats(root_lat, abs_offset=0)

        t = 24
        abs_offset = 12
        end_stats = protection.compute_ending_head_stats(end_lat, abs_offset=abs_offset + t)
        gen = make_clip(t, shadow_v=-0.75, mid_v=0.00, hi_v=0.55)

        out = protection._stabilize_video(
            gen, root_stats, abs_offset=abs_offset, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True,
            tail_stats=tail_stats, end_stats=end_stats, same_shot=True,
            seam_feather=protection.SEAM_FEATHER_TOKENS, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS)

        mids = [protection._compute_rgb_photometric_stats(out[:, :, k:k + 1])[0].mean().item() for k in range(t)]
        # Opening token meets tail_mid (-0.06), interior sits near soft-clamped far_mid (~+0.022), closing meets end_mid (+0.10).
        self.assertAlmostEqual(mids[0], -0.06, delta=0.01)
        self.assertGreater(mids[11], mids[0] + 0.05)
        self.assertLess(mids[11], mids[t - 1] - 0.05)
        self.assertAlmostEqual(mids[t - 1], 0.10, delta=0.01)
        # Monotonic rise across opening seam_feather and closing end_feather (no 2-token cliff at t - 2).
        self.assertGreater(mids[4], mids[1] + 0.01)
        self.assertGreater(mids[t - 1], mids[t - 2])
        self.assertGreater(mids[t - 2], mids[t - 3])

        # Short spans (t < 2 * SEAM_FEATHER_TOKENS) and post-cut (same_shot=False) cosine-bridge directly
        # from tail_mid (-0.06) to end_mid (+0.10) without pulling toward a distant root (-0.30).
        distant_root_stats = protection.compute_phase_stats(
            make_clip(12, shadow_v=-0.85, mid_v=-0.30, hi_v=0.55), abs_offset=0)
        for t_span, same_shot in ((1, True), (2, True), (10, True), (22, False)):
            es = protection.compute_ending_head_stats(end_lat, abs_offset=abs_offset + t_span)
            g_span = make_clip(t_span, shadow_v=-0.75, mid_v=0.00, hi_v=0.55)
            o_span = protection._stabilize_video(
                g_span, distant_root_stats, abs_offset=abs_offset, strength=0.0, mean_strength=1.0,
                match_mean=False, photometric=True,
                tail_stats=tail_stats, end_stats=es, same_shot=same_shot,
                seam_feather=protection.SEAM_FEATHER_TOKENS, end_feather=protection.SEAM_FEATHER_TOKENS,
                seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS)
            self.assertTrue(bool(torch.isfinite(o_span).all()))
            span_mids = [protection._compute_rgb_photometric_stats(o_span[:, :, k:k + 1])[0].mean().item() for k in range(t_span)]
            for m in span_mids:
                self.assertGreaterEqual(m, -0.07)
                self.assertLessEqual(m, 0.11)
            if t_span == 1:
                self.assertAlmostEqual(span_mids[0], 0.02, delta=0.015)
            else:
                self.assertAlmostEqual(span_mids[0], -0.06, delta=0.01)
                self.assertAlmostEqual(span_mids[-1], 0.10, delta=0.01)
                for a, b in zip(span_mids, span_mids[1:]):
                    self.assertGreaterEqual(b, a - 1e-4)

    def test_post_cut_suffix_pinned_anchors_full_and_photometric_to_end_stats(self):
        torch.manual_seed(508)
        t = 16
        # (a) Full mode (match_mean=True): post-cut suffix-pinned run anchors mean strictly to end_mean
        #     across all tokens, including early lead-in tokens outside SEAM_FEATHER_TOKENS.
        anchor = torch.full((1, 24, 10, 6, 6), -1.2) + torch.randn(1, 24, 10, 6, 6) * 0.15
        end_vid = torch.full((1, 24, 7, 6, 6), 1.2) + torch.randn(1, 24, 7, 6, 6) * 0.15
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        end_stats = protection.compute_ending_head_stats(end_vid, abs_offset=t)
        gen = torch.zeros(1, 24, t, 6, 6)

        out_full_cut = protection._stabilize_video(
            gen, stats, abs_offset=0, strength=1.0, mean_strength=1.0, match_mean=True,
            tail_stats=None, end_stats=end_stats, same_shot=False,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=0, end_ramp=protection.SEAM_RAMP_TOKENS, local_mean=True,
        )
        for k in (0, 1, 4, 7, 11, 15):
            phase = 0 if k % 5 == 0 else 1
            expected = end_stats[phase].mean.mean().item()
            self.assertLess(abs(out_full_cut[:, :, k].mean().item() - expected), 0.15)

        # Single-token span (t=1) anchors strictly to end_mean when same_shot=False.
        end_stats_1 = protection.compute_ending_head_stats(end_vid, abs_offset=1)
        out_full_1 = protection._stabilize_video(
            torch.zeros(1, 24, 1, 6, 6), stats, abs_offset=0, strength=1.0, mean_strength=1.0, match_mean=True,
            tail_stats=None, end_stats=end_stats_1, same_shot=False,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=0, end_ramp=protection.SEAM_RAMP_TOKENS, local_mean=True,
        )
        self.assertLess(abs(out_full_1[:, :, 0].mean().item() - end_stats_1[0].mean.mean().item()), 0.15)

        # open_ramp weighting is preserved when seam_ramp > 0.
        out_full_ramp = protection._stabilize_video(
            gen, stats, abs_offset=0, strength=1.0, mean_strength=1.0, match_mean=True,
            tail_stats=None, end_stats=end_stats, same_shot=False,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=2, end_ramp=protection.SEAM_RAMP_TOKENS, local_mean=True,
        )
        self.assertGreater(out_full_ramp[:, :, 0].mean().item(), 0.25)
        self.assertLess(out_full_ramp[:, :, 0].mean().item(), out_full_ramp[:, :, 2].mean().item() - 0.5)

        # Contrast with same_shot=True: early lead-in tokens outside end_feather still pull toward anc_mean.
        out_full_same = protection._stabilize_video(
            gen, stats, abs_offset=0, strength=1.0, mean_strength=1.0, match_mean=True,
            tail_stats=None, end_stats=end_stats, same_shot=True,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=0, end_ramp=protection.SEAM_RAMP_TOKENS, local_mean=True,
        )
        self.assertLess(abs(out_full_same[:, :, 0].mean().item() - stats[0].mean.mean().item()), 0.15)
        self.assertLess(abs(out_full_same[:, :, t - 1].mean().item() - end_stats[1].mean.mean().item()), 0.15)

        # (b) Photometric mode (match_mean=False, photometric=True): post-cut suffix-pinned run anchors
        #     t_mid and t_y15 strictly to end_mid and end_y15 across all tokens.
        def make_clip(t_len, shadow_v, mid_v, hi_v):
            rgb = torch.full((1, 3, t_len, 16, 8), mid_v)
            rgb[:, :, :, :3, :] = shadow_v
            rgb[:, :, :, 13:, :] = hi_v
            return _latent_from_rgb_map(rgb)

        root_lat = make_clip(10, shadow_v=-0.85, mid_v=-0.10, hi_v=0.55)
        end_lat = make_clip(6, shadow_v=-0.45, mid_v=0.12, hi_v=0.55)
        gen_lat = make_clip(t, shadow_v=-0.70, mid_v=0.00, hi_v=0.55)

        p_root_stats = protection.compute_phase_stats(root_lat, abs_offset=0)
        p_end_stats = protection.compute_ending_head_stats(end_lat, abs_offset=t)

        out_photo_cut = protection._stabilize_video(
            gen_lat, p_root_stats, abs_offset=0, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True,
            tail_stats=None, end_stats=p_end_stats, same_shot=False,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=0, end_ramp=protection.SEAM_RAMP_TOKENS,
        )
        for k in (0, 1, 4, 7, 11, 15):
            mid_k, y15_k, _ = protection._compute_rgb_photometric_stats(out_photo_cut[:, :, k:k + 1])
            self.assertAlmostEqual(mid_k.mean().item(), 0.12, delta=0.02)
            self.assertGreater(y15_k.item(), -0.60)

        # Absent root_mid (e.g. minimal 4-tuple root stats) with end_mid present still anchors to end_mid / end_y15.
        root_no_photo = {
            p: (st[0], st[1], st[2], st[3]) for p, st in p_root_stats.items()
        }
        for same_shot_flag in (False, True):
            out_no_root_mid = protection._stabilize_video(
                gen_lat, root_no_photo, abs_offset=0, strength=0.0, mean_strength=1.0,
                match_mean=False, photometric=True,
                tail_stats=None, end_stats=p_end_stats, same_shot=same_shot_flag,
                seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS,
                seam_ramp=0, end_ramp=protection.SEAM_RAMP_TOKENS,
            )
            mid_0, y15_0, _ = protection._compute_rgb_photometric_stats(out_no_root_mid[:, :, 0:1])
            self.assertAlmostEqual(mid_0.mean().item(), 0.12, delta=0.02)
            self.assertGreater(y15_0.item(), -0.60)

        # Contrast with same_shot=True (root_mid present): early token feathers to root_mid, closing to end_mid.
        out_photo_same = protection._stabilize_video(
            gen_lat, p_root_stats, abs_offset=0, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True,
            tail_stats=None, end_stats=p_end_stats, same_shot=True,
            seam_feather=0, end_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=0, end_ramp=protection.SEAM_RAMP_TOKENS,
        )
        mid_same_0, _, _ = protection._compute_rgb_photometric_stats(out_photo_same[:, :, 0:1])
        mid_same_end, _, _ = protection._compute_rgb_photometric_stats(out_photo_same[:, :, t - 1:t])
        self.assertAlmostEqual(mid_same_0.mean().item(), -0.10, delta=0.02)
        self.assertAlmostEqual(mid_same_end.mean().item(), 0.12, delta=0.02)

    def test_patch_model_end_to_end_ending_true_and_none_invariance(self):
        torch.manual_seed(505)
        # (a) ending=True in both 'full' and 'photometric' modes preserves originals & ending_video bit-identically
        #     and pulls closing generated tokens toward ending_video in post-CFG denoised output.
        for mode in ('full', 'photometric'):
            latent, segment, front = carried(ending=True)
            # Make prefix dark and ending bright so the closing-seam pull is clearly measurable.
            if mode == 'full':
                segment.carried_video.fill_(-1.0)
                segment.ending_video.fill_(1.5)
                latent['samples'].tensors[0][:, :, :12] = segment.carried_video
                latent['samples'].tensors[0][:, :, -7:] = segment.ending_video
                latent['samples'].tensors[0][:, :, 12:-7] = 0.0
                anchor = torch.full((1, 24, 12, 4, 4), -0.8) + torch.randn(1, 24, 12, 4, 4) * 0.2
            else:
                pref_rgb = torch.zeros(1, 3, 12, 4, 4)
                pref_rgb[:, :, :, :2, :] = -0.55
                pref_rgb[:, :, :, 2:, :] = 0.30
                end_rgb = torch.zeros(1, 3, 7, 4, 4)
                end_rgb[:, :, :, :2, :] = -0.35
                end_rgb[:, :, :, 2:, :] = 0.45
                segment.carried_video.copy_(_latent_from_rgb_map(pref_rgb))
                segment.ending_video.copy_(_latent_from_rgb_map(end_rgb))
                latent['samples'].tensors[0][:, :, :12] = segment.carried_video
                latent['samples'].tensors[0][:, :, -7:] = segment.ending_video
                gen_rgb = torch.zeros(1, 3, latent['samples'].tensors[0].shape[2] - 19, 4, 4)
                gen_rgb[:, :, :, :2, :] = -0.55
                gen_rgb[:, :, :, 2:, :] = 0.30
                latent['samples'].tensors[0][:, :, 12:-7] = _latent_from_rgb_map(gen_rgb)
                anchor = _latent_from_rgb_map(pref_rgb)

            prepared, originals = protection.prepare_latent(latent, segment, front)
            base = patcher()
            with mock.patch.object(protection, '_current_source'):
                model, receipt = protection.patch_model(
                    base, prepared, segment, originals, None,
                    dict(method=protection.METHOD, source_stamp=[1, 2]),
                    anchor_video=anchor, anchor_offset=0, strength=0.80, mode=mode)
                outputs, guider = run(model, prepared, steps=3)
            self.assertTrue(receipt.complete)
            for out in outputs:
                self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], originals))
                self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, -7:], segment.ending_video))
            # Inspect stabilized post-CFG denoised x0: closing generated token pulled toward ending vs opening token.
            import comfy.utils
            den_v, _ = comfy.utils.unpack_latents(guider.denoised_outputs[-1], guider.model_patcher.model.latent_shapes)
            if mode == 'full':
                self.assertGreater(den_v[:, :, -8].mean().item(), den_v[:, :, 12].mean().item() + 0.5)
            else:
                mid_open, _, _ = protection._compute_rgb_photometric_stats(den_v[:, :, 12:13])
                mid_close, _, _ = protection._compute_rgb_photometric_stats(den_v[:, :, -8:-7])
                self.assertGreater(mid_close.mean().item(), mid_open.mean().item() + 0.03)

        # (b) ending_video is None -> output is strictly identical to calling _stabilize_video without end_stats.
        torch.manual_seed(506)
        latent_no_end, seg_no_end, front_no_end = carried(ending=False)
        self.assertIsNone(seg_no_end.ending_video)
        prep_no_end, orig_no_end = protection.prepare_latent(latent_no_end, seg_no_end, front_no_end)
        anc = torch.randn(1, 24, 12, 4, 4) * 0.4 + 0.2
        base = patcher()
        with mock.patch.object(protection, '_current_source'):
            m1, r1 = protection.patch_model(
                base, prep_no_end, seg_no_end, orig_no_end, None,
                dict(method=protection.METHOD, source_stamp=[1, 2]),
                anchor_video=anc, anchor_offset=0, strength=0.70, mode='full')
            out1, _ = run(m1, prep_no_end, steps=3)
        self.assertTrue(r1.complete)
        for out in out1:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], orig_no_end))
        # Direct _stabilize_video equivalence when end_stats=None, end_feather=0.
        gen = torch.randn(1, 24, 16, 4, 4) * 0.5
        st = protection.compute_phase_stats(anc, abs_offset=0)
        ts = protection.compute_carried_tail_stats(orig_no_end)
        a = protection._stabilize_video(gen, st, abs_offset=12, strength=0.70, tail_stats=ts, seam_feather=8, seam_ramp=2, local_mean=True)
        b = protection._stabilize_video(gen, st, abs_offset=12, strength=0.70, tail_stats=ts, end_stats=None, seam_feather=8, end_feather=0, seam_ramp=2, end_ramp=0, local_mean=True)
        self.assertTrue(torch.equal(a, b))


if __name__ == '__main__':
    unittest.main()
