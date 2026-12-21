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


if __name__ == '__main__':
    unittest.main()
