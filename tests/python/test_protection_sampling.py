import math
import types
import unittest
from unittest import mock

import torch
from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
import comfy.latent_formats
import comfy.model_base
import comfy.model_patcher
import comfy.patcher_extension as pe
import comfy.samplers
import comfy.utils
from comfy.nested_tensor import NestedTensor
from comfy_extras.nodes_custom_sampler import SamplerCustomAdvanced
from h3_continuity import disk_cache, protection
from tests.python.test_protection_latent import carried


def patcher():
    core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
    torch.nn.Module.__init__(core)
    core.diffusion_model = types.SimpleNamespace(patch_size=(1,2,2))
    core.latent_format = comfy.latent_formats.MiniMaxH3AV()
    core.model_sampling = types.SimpleNamespace(audio_scale=3.)
    core.latent_shapes = None
    return comfy.model_patcher.ModelPatcher(core, torch.device('cpu'), torch.device('cpu'))


class CpuGuider(comfy.samplers.CFGGuider):
    """Run the real core pack/mask/wrapper/post-cfg/callback dispatch; only weight evaluation is synthetic."""
    def __init__(self, model):
        super().__init__(model)
        self.calls = []
        self.denoised_outputs = []
        self.raw_predictions = []
        self.fail = False
        self.extra_sigmas = []
        self.cfg_batch = False

    def outer_sample(self, noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                     disable_pbar=False, seed=None, latent_shapes=None):
        core = self.model_patcher.model
        core.latent_shapes = latent_shapes
        conditions = core._denoise_mask_values(denoise_mask, latent_shapes) if denoise_mask is not None else {}
        self.initial_mask = conditions['denoise_mask'].clone() if 'denoise_mask' in conditions else None
        fn = self.model_options.get('model_function_wrapper')
        x = core.process_latent_in(latent_image)
        def predict(xx, tt, **c):
            video, audio = comfy.utils.unpack_latents(xx, c['latent_shapes'])
            mask = c['denoise_mask'].clone() if c.get('denoise_mask') is not None else None
            payload = c.get('minimax_payload')
            if payload and hasattr(self, 'seen_payloads'):
                self.seen_payloads.append(payload)
            self.calls.append((float(tt[0]), tuple(video.shape), mask, audio.clone()))
            if hasattr(self, 'custom_predict'):
                return self.custom_predict(xx, tt, **c)
            return xx.clone()
        for i, sigma in enumerate(sigmas[:-1]):
            c = dict(conditions, latent_shapes=latent_shapes, transformer_options={'sample_sigmas':sigmas})
            if hasattr(self, 'extra_payload'):
                c['minimax_payload'] = self.extra_payload
            for s in (sigma, sigma, *[v for index,v in self.extra_sigmas if index == i]):
                xx = torch.cat((x,x),dim=0) if self.cfg_batch else x
                prediction = fn(predict,dict(input=xx,timestep=torch.full((xx.shape[0],),float(s)),c=c,
                                           cond_or_uncond=[0,1] if self.cfg_batch else [0]))
                assert prediction.shape == xx.shape
                self.raw_predictions.append(prediction.clone())
                if self.cfg_batch:
                    cond_p, uncond_p = prediction.chunk(2, dim=0)
                else:
                    cond_p, uncond_p = prediction, torch.zeros_like(prediction)
                denoised = comfy.samplers.cfg_function(
                    core, cond_p, uncond_p, self.cfg, x,
                    torch.full((x.shape[0],), float(s)), model_options=self.model_options)
                assert denoised.shape == x.shape
                self.denoised_outputs.append(denoised.clone())
            if self.fail:
                raise RuntimeError('sampler failed')
            if callback:
                callback(i, x + 9, x, len(sigmas)-1)
        return core.process_latent_out(x+5)


def run(model, latent, *, steps=8, callback=None, fail=False, extra_sigmas=(), cfg_batch=False,
        cfg=1.0, payload=None, custom_predict=None):
    guider = CpuGuider(model)
    guider.fail = fail
    guider.extra_sigmas = extra_sigmas
    guider.cfg_batch = cfg_batch
    guider.set_cfg(cfg)
    if custom_predict is not None:
        guider.custom_predict = custom_predict
    if payload is not None:
        guider.extra_payload = payload
        guider.seen_payloads = []
    noise = types.SimpleNamespace(seed=1, generate_noise=lambda latent: NestedTensor([torch.zeros_like(t) for t in latent['samples'].tensors]))
    def prepare_callback(model, steps, output):
        def capture(i, x0, x, total):
            output['x0'] = x0
            if callback:
                callback(i, x0, x, total)
        return capture
    with mock.patch('latent_preview.prepare_callback', side_effect=prepare_callback):
        result = SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1,0,steps+1), latent)
    return result.args, guider


class ProtectionSamplingTest(unittest.TestCase):
    def setup_run(self, *, capstone=True, ending=False):
        latent, segment, front = carried(ending=ending)
        prepared, originals = protection.prepare_latent(latent, segment, front)
        base = patcher()
        descriptor = dict(method=protection.METHOD, source_stamp=[1,2])
        with mock.patch.object(protection, '_current_source'):
            model, receipt = protection.patch_model(base, prepared, segment, originals,
                                                    front if capstone else None, descriptor)
        return base, model, prepared, segment, originals, receipt

    def test_normal_and_denoised_outputs_restore_every_carried_slot(self):
        base, model, prepared, segment, original, receipt = self.setup_run()
        callbacks=[]
        with mock.patch.object(protection, '_current_source'):
            (normal, denoised), guider = run(model, prepared, callback=lambda *a:callbacks.append(a))
        self.assertEqual(len(callbacks),8)
        for output in (normal, denoised):
            self.assertTrue(torch.equal(output['samples'].tensors[0][:,:,:12], original))
            self.assertEqual(output['samples'].tensors[0].shape, prepared['samples'].tensors[0].shape)
            self.assertIn(disk_cache.content_digest(output['samples']), receipt.accepted)
        self.assertFalse(torch.equal(normal['samples'].tensors[0][:,:,12:], denoised['samples'].tensors[0][:,:,12:]))
        self.assertNotIn('model_function_wrapper',base.model_options)
        self.assertEqual(base.wrappers,{})
        self.assertTrue(receipt.complete)

    def test_callback_uses_internal_coordinates_and_preserves_previews(self):
        _,model,prepared,segment,original,receipt=self.setup_run(capstone=False)
        model.model.latent_format.scale_factor=2.
        with mock.patch.object(protection,'_current_source'):
            (normal,denoised),guider=run(model,prepared)
        for output in (normal,denoised):
            self.assertTrue(torch.equal(output['samples'].tensors[0][:,:,:12],original))
        # Free audio remains the sampler's prediction, including native AV scaling.
        expected=model.model.process_latent_out(model.model.process_latent_in(prepared['samples'])+9).tensors[1]
        self.assertTrue(torch.equal(denoised['samples'].tensors[1][...,segment.carried_ticks:],expected[...,segment.carried_ticks:]))

    def test_phase_stabilization_clamps_contrast_hf_and_tapers_over_schedule(self):
        self.assertAlmostEqual(protection._schedule_weight(0.70, 0.0), 0.70)
        self.assertAlmostEqual(protection._schedule_weight(0.70, 0.75), 0.70)
        self.assertAlmostEqual(protection._schedule_weight(0.70, 1.0), 0.35)
        torch.manual_seed(7)
        anchor = torch.randn(1, 24, 15, 6, 6) * 0.5 + 0.25
        # Phase 0 (t%5==0) has distinct mean/std from phase 1 (t%5!=0)
        for t in range(15):
            if t % 5 == 0:
                anchor[:, :, t] = anchor[:, :, t] * 0.6 - 0.5
        stats = protection.compute_phase_stats(anchor[:, :, 12:], abs_offset=12)
        gen = torch.randn(1, 24, 8, 6, 6) * 1.4 - 0.8
        # Inject checkerboard HF spike into first 12 channels
        gen[:, :12, :, ::2, ::2] += 1.5
        full_out = protection._stabilize_video(gen, stats, abs_offset=12, strength=1.0, match_mean=True)
        co_out = protection._stabilize_video(gen, stats, abs_offset=12, strength=1.0, match_mean=False)
        self.assertLess((full_out[:, :, 3].mean() - anchor[:, :, 0].mean()).abs().max().item(), 1.5)
        self.assertTrue(torch.allclose(co_out.mean(dim=(2,3,4)), gen.mean(dim=(2,3,4)), atol=1e-4))
        # Upper-clamped std: oversized channels are damped down, quiet channels are not boosted above anchor
        self.assertLess(full_out.std(dim=(2,3,4)).mean().item(), gen.std(dim=(2,3,4)).mean().item())
        quiet = torch.randn(1, 24, 8, 6, 6) * 0.1 + 0.25
        quiet_out = protection._stabilize_video(quiet, stats, abs_offset=12, strength=1.0, match_mean=False)
        self.assertTrue(torch.allclose(quiet_out, quiet, atol=1e-4))

    def test_video_memory_refs_stabilize_while_user_refs_keyframes_and_images_stay_untouched(self):
        torch.manual_seed(11)
        latent, segment, front = carried()
        prepared, originals = protection.prepare_latent(latent, segment, front)
        anchor = torch.randn(1, 24, 12, 4, 4) * 0.4 + 0.5
        kf_t = torch.randn(1, 24, 1, 4, 4)
        img_t = torch.randn(1, 24, 1, 4, 4)
        user_vid_t = torch.randn(1, 24, 5, 4, 4) * 2.0 - 1.5
        user_va_t = torch.randn(1, 24, 5, 4, 4) * 2.0 - 1.5
        mem_vid_t = torch.randn(1, 24, 5, 4, 4) * 2.0 - 1.5
        mem_va_t = torch.randn(1, 24, 5, 4, 4) * 2.0 - 1.5
        mem_short_t = torch.randn(1, 24, 2, 4, 4) * 2.0 - 1.5
        payload = {
            'keyframes': [{'latent': kf_t}],
            'refs': [
                {'kind': 'image', 'latent': img_t},
                {'kind': 'video', 'latent': user_vid_t},
                {'kind': 'video_audio', 'latent': user_va_t},
                {'kind': 'video', 'latent': mem_vid_t, 'h3c_memory': True},
                {'kind': 'video_audio', 'latent': mem_va_t, 'h3c_memory': True},
                {'kind': 'video', 'latent': mem_short_t, 'h3c_memory': True},
            ],
            'cond_video_latents': [kf_t, img_t, user_vid_t, user_va_t, mem_vid_t, mem_va_t, mem_short_t],
        }
        base = patcher()
        with mock.patch.object(protection, '_current_source'):
            model, receipt = protection.patch_model(
                base, prepared, segment, originals, front, dict(method=protection.METHOD, source_stamp=[1,2]),
                anchor_video=anchor, anchor_offset=0, strength=0.70, mode='full')
            _, guider = run(model, prepared, steps=2, payload=payload)
        seen = guider.seen_payloads[0]['cond_video_latents']
        # Keyframes, images, and user-supplied @video* refs (without h3c_memory) stay untouched.
        self.assertTrue(torch.equal(seen[0], kf_t))
        self.assertTrue(torch.equal(seen[1], img_t))
        self.assertTrue(torch.equal(seen[2], user_vid_t))
        self.assertTrue(torch.equal(seen[3], user_va_t))
        # H3 Continuity visual-memory refs stabilize toward the anchor.
        self.assertFalse(torch.equal(seen[4], mem_vid_t))
        self.assertFalse(torch.equal(seen[5], mem_va_t))
        self.assertFalse(torch.equal(seen[6], mem_short_t))
        self.assertLess((seen[4].mean() - anchor.mean()).abs().item(), (mem_vid_t.mean() - anchor.mean()).abs().item())
        # Tiny 2-token memory windows keep std damped but cap mean forcing (never 100% forced to anchor mean).
        self.assertLess(seen[6].std().item(), mem_short_t.std().item())
        full_shift = (seen[4].mean() - mem_vid_t.mean()).abs().item()
        short_shift = (seen[6].mean() - mem_short_t.mean()).abs().item()
        self.assertLess(short_shift, full_shift * 0.5)
        self.assertGreater((seen[6].mean() - anchor.mean()).abs().item(), 0.5)

    def test_memory_references_tags_h3c_memory_blocks(self):
        from h3_continuity import conditioning
        class FakeVae:
            def decode(self, video):
                return torch.zeros(1, 17, 8, 8, 3)
        vid5 = torch.randn(1, 24, 5, 4, 4)
        vid2 = torch.randn(1, 24, 2, 4, 4)
        _, blocks = conditioning.memory_references(object(), FakeVae(), [vid5, vid2], memory_frames=(17, 5))
        self.assertEqual(len(blocks), 2)
        for blk, src in zip(blocks, (vid5, vid2)):
            self.assertIs(blk['h3c_memory'], True)
            self.assertEqual(blk['kind'], 'video')
            self.assertIs(blk['latent'], src)

    def test_sawtooth_snap_eliminated_and_feathered_on_same_shot_continuation(self):
        torch.manual_seed(21)
        # Clean scene anchor is bright (+0.8), carried tail drifted darker (-0.8): a 1.6 latent mean gap.
        anchor = torch.randn(1, 24, 15, 6, 6) * 0.35 + 0.8
        carried_tail = torch.randn(1, 24, 12, 6, 6) * 0.35 - 0.8
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(carried_tail)
        # Case 1: DiT opens smoothly at carried tail mean (-0.8). Opening token must NOT snap toward +0.8!
        gen_smooth = torch.randn(1, 24, 14, 6, 6) * 0.35 - 0.8
        out_smooth = protection._stabilize_video(
            gen_smooth, stats, abs_offset=12, strength=0.70, mean_strength=0.70, match_mean=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, local_mean=True,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM)
        tail_p1_mean = tail_stats[1][0].mean().item()
        anc_p1_mean = stats[1][0].mean().item()
        tok0_mean = out_smooth[:, :, 0].mean().item()
        tok_far_mean = out_smooth[:, :, 10].mean().item()
        # Opening token stays right at carried tail mean (eliminating the sawtooth snap).
        self.assertLess(abs(tok0_mean - tail_p1_mean), 0.12)
        # Downstream tokens feather gently toward anchor, soft-clamped by ROOT_PULL_MAX_STD * anc_std.
        self.assertGreater(tok_far_mean, tok0_mean)
        self.assertLess(abs(tok_far_mean - tail_p1_mean), 0.35 * protection.ROOT_PULL_MAX_STD * 1.5 + 0.15)
        self.assertLess(tok_far_mean, anc_p1_mean - 1.0)
        # Case 2: Raw DiT jumps +1.5 brighter at the opening seam; opening token is pulled back toward tail_mean.
        gen_jump = gen_smooth + 1.5
        out_jump = protection._stabilize_video(
            gen_jump, stats, abs_offset=12, strength=0.70, mean_strength=0.70, match_mean=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=protection.SEAM_FEATHER_TOKENS,
            seam_ramp=protection.SEAM_RAMP_TOKENS, local_mean=True,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM)
        self.assertLess(abs(out_jump[:, :, 0].mean().item() - tail_p1_mean), 0.65)
        # Case 3: Contrast/std clamping ramps smoothly over seam_ramp tokens (idx=0 damped less than idx=2).
        gen_hot = torch.randn(1, 24, 10, 6, 6) * 2.0 - 0.8
        out_hot = protection._stabilize_video(
            gen_hot, stats, abs_offset=12, strength=1.0, mean_strength=1.0, match_mean=False,
            tail_stats=tail_stats, same_shot=True, seam_feather=8, seam_ramp=2, local_mean=True)
        std0 = out_hot[:, :, 0].std().item()
        std1 = out_hot[:, :, 1].std().item()
        std2 = out_hot[:, :, 2].std().item()
        self.assertGreater(std0, std1)
        self.assertGreater(std1, std2)

    def test_post_cut_continuation_anchors_mean_to_carried_tail_and_clamps_std_from_root(self):
        torch.manual_seed(22)
        root_anchor = torch.randn(1, 24, 15, 6, 6) * 0.3 + 1.0
        carried_tail = torch.randn(1, 24, 12, 6, 6) * 0.3 - 1.0
        stats = protection.compute_phase_stats(root_anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(carried_tail)
        gen = torch.randn(1, 24, 14, 6, 6) * 1.8 - 1.0
        gen[:, :12, :, ::2, ::2] += 1.2
        out = protection._stabilize_video(
            gen, stats, abs_offset=12, strength=0.85, mean_strength=0.85, match_mean=True,
            tail_stats=tail_stats, same_shot=False, seam_feather=8, seam_ramp=2, local_mean=True)
        tail_p1_mean = tail_stats[1][0].mean().item()
        # Even deep into the clip (idx=10), post-cut continuation mean stays pinned to carried tail, never pulled to +1.0.
        self.assertLess(abs(out[:, :, 0].mean().item() - tail_p1_mean), 0.18)
        self.assertLess(abs(out[:, :, 10].mean().item() - tail_p1_mean), 0.18)
        # Std and HF overshoot are still damped down toward root stats.
        self.assertLess(out[:, :, 4:].std().item(), gen[:, :, 4:].std().item() * 0.6)

    def test_intra_clip_pan_preserves_opening_seam_mean(self):
        torch.manual_seed(23)
        anchor = torch.randn(1, 24, 15, 6, 6) * 0.4
        carried_tail = torch.randn(1, 24, 12, 6, 6) * 0.4
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(carried_tail)
        # Smooth brightening pan from 0.0 at idx=0 to +3.0 at idx=19.
        ramp = torch.linspace(0.0, 3.0, 20).view(1, 1, 20, 1, 1)
        gen = torch.randn(1, 24, 20, 6, 6) * 0.4 + ramp
        out_local = protection._stabilize_video(
            gen, stats, abs_offset=12, strength=0.70, mean_strength=0.70, match_mean=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=8, seam_ramp=2, local_mean=True)
        out_global = protection._stabilize_video(
            gen, stats, abs_offset=12, strength=0.70, mean_strength=0.70, match_mean=True,
            tail_stats=tail_stats, same_shot=True, seam_feather=8, seam_ramp=2, local_mean=False)
        # Local temporal mean keeps idx=0 near 0.0 instead of shifting it backward to -1.0 like clip-wide mean.
        self.assertLess(abs(out_local[:, :, 0].mean().item()), 0.25)
        self.assertLess(out_global[:, :, 0].mean().item(), -0.6)

    def test_split_final_step_schedule_and_phase1_motion_headroom(self):
        self.assertAlmostEqual(protection._schedule_weight(0.70, 1.0), 0.35)
        self.assertAlmostEqual(protection._mean_schedule_weight(0.70, 0.0), 0.70)
        self.assertAlmostEqual(protection._mean_schedule_weight(0.70, 0.75), 0.70)
        self.assertAlmostEqual(protection._mean_schedule_weight(0.70, 1.0), 0.70 * protection.MEAN_TAIL_FLOOR)
        self.assertEqual(protection._schedule_weights(0.70, 1.0), (0.70 * protection.MEAN_TAIL_FLOOR, 0.35))

        # Construct smooth low-frequency spatial field (minimal HF) to isolate std headroom per phase.
        torch.manual_seed(24)
        grid_y = torch.linspace(-1.0, 1.0, 8).view(1, 1, 1, 8, 1)
        grid_x = torch.linspace(-1.0, 1.0, 8).view(1, 1, 1, 1, 8)
        base_field = (grid_y + grid_x).expand(1, 24, 10, 8, 8).clone()
        stats = protection.compute_phase_stats(base_field, abs_offset=0)
        # 1.10x std on both phases: below PHASE1_STD_HEADROOM (1.15) for phase-1, above 1.0 for phase-0.
        gen_motion = base_field * 1.10
        out = protection._stabilize_video(
            gen_motion, stats, abs_offset=0, strength=1.0, match_mean=False,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM)
        p0_ratio = (out[:, :, [0, 5]].std() / base_field[:, :, [0, 5]].std()).item()
        p1_ratio = (out[:, :, [1, 2, 3, 4, 6, 7, 8, 9]].std() / base_field[:, :, [1, 2, 3, 4, 6, 7, 8, 9]].std()).item()
        self.assertLess(p0_ratio, 1.03)
        self.assertGreater(p1_ratio, 1.08)

        # Even with phase-1 std headroom, checkerboard HF overshoot on phase-1 is still damped down.
        gen_hf = base_field.clone()
        gen_hf[:, :, [1, 2, 3, 4, 6, 7, 8, 9], ::2, ::2] += 0.35
        out_hf = protection._stabilize_video(
            gen_hf, stats, abs_offset=0, strength=1.0, match_mean=False,
            phase1_std_headroom=protection.PHASE1_STD_HEADROOM)
        _, raw_high = protection._split_hf(gen_hf[:, :, [1, 2, 3, 4, 6, 7, 8, 9]])
        _, out_high = protection._split_hf(out_hf[:, :, [1, 2, 3, 4, 6, 7, 8, 9]])
        self.assertLess(out_high.pow(2).mean().sqrt().item(), raw_high.pow(2).mean().sqrt().item() * 0.5)

    def test_post_cfg_stabilizes_cfg_gt_1_without_distorting_uncond_and_runs_at_cfg_1(self):
        torch.manual_seed(25)
        latent, segment, front = carried()
        prepared, originals = protection.prepare_latent(latent, segment, front)
        # Anchor and carried tail both sit near 0.0.
        anchor = torch.randn(1, 24, 15, 4, 4) * 0.3
        base = patcher()
        # Case A: BasicGuider (cfg=1.0, cfg_batch=False) runs post_cfg and never leaks options onto base.
        with mock.patch.object(protection, '_current_source'):
            model_cfg1, receipt_cfg1 = protection.patch_model(
                base, prepared, segment, originals, front, dict(method=protection.METHOD, source_stamp=[1, 2]),
                anchor_video=anchor, anchor_offset=0, strength=0.70, mode='full')
            outputs_cfg1, _ = run(model_cfg1, prepared, steps=4, cfg=1.0, cfg_batch=False)
        self.assertTrue(receipt_cfg1.complete)
        self.assertGreater(receipt_cfg1.post_cfg_calls, 0)
        self.assertNotIn('sampler_post_cfg_function', base.model_options)
        for out in outputs_cfg1:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], originals))

        # Case B: CFGGuider (cfg=4.0, cfg_batch=True) leaves raw uncond/cond untouched pre-CFG,
        # and stabilizes the post-CFG amplified denoised x0.
        def biased_predict(xx, tt, **c):
            v, a = comfy.utils.unpack_latents(xx, c['latent_shapes'])
            v_out = v.clone()
            v_out[0, :, 12:] = 2.0   # cond drifted bright
            v_out[1, :, 12:] = -0.5  # uncond sits at -0.5 -> raw CFG(4) = -0.5 + 4*(2.5) = +9.5
            return comfy.utils.pack_latents((v_out, a))[0]

        with mock.patch.object(protection, '_current_source'):
            model_cfg4, receipt_cfg4 = protection.patch_model(
                base, prepared, segment, originals, front, dict(method=protection.METHOD, source_stamp=[1, 2]),
                anchor_video=anchor, anchor_offset=0, strength=0.80, mode='full')
            outputs_cfg4, guider_cfg4 = run(
                model_cfg4, prepared, steps=4, cfg=4.0, cfg_batch=True, custom_predict=biased_predict)
        self.assertTrue(receipt_cfg4.complete)
        self.assertEqual(receipt_cfg4.post_cfg_calls, len(guider_cfg4.denoised_outputs))
        self.assertNotIn('sampler_post_cfg_function', base.model_options)
        # Pre-CFG raw predictions remain completely unmodified (uncond is NOT warped toward anchor).
        raw_v, _ = comfy.utils.unpack_latents(guider_cfg4.raw_predictions[-1], guider_cfg4.model_patcher.model.latent_shapes)
        self.assertAlmostEqual(raw_v[0, :, 12:].mean().item(), 2.0, places=4)
        self.assertAlmostEqual(raw_v[1, :, 12:].mean().item(), -0.5, places=4)
        # Post-CFG denoised x0 was stabilized strongly down from raw CFG +9.5 toward tail/anchor (~0.0).
        post_v, _ = comfy.utils.unpack_latents(guider_cfg4.denoised_outputs[-1], guider_cfg4.model_patcher.model.latent_shapes)
        self.assertLess(post_v[0, :, 12:].mean().item(), 4.0)
        for out in outputs_cfg4:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], originals))

    def test_existing_wrappers_cfg_batches_and_audio_survive(self):
        latent,segment,front=carried()
        prepared,original=protection.prepare_latent(latent,segment,front)
        base=patcher(); seen=[]
        def prev(fn,args):
            seen.append(args['cond_or_uncond'])
            return fn(args['input'],args['timestep'],**args['c'])
        base.set_model_unet_function_wrapper(prev)
        base.add_wrapper_with_key(pe.WrappersMP.OUTER_SAMPLE,'existing',lambda executor,*a,**k:executor(*a,**k))
        with mock.patch.object(protection,'_current_source'):
            model,receipt=protection.patch_model(base,prepared,segment,original,front,dict(source_stamp=[1,2]))
            outputs,guider=run(model,prepared,cfg_batch=True)
        self.assertTrue(seen)
        self.assertTrue(all(x==[0,1] for x in seen))
        self.assertIs(base.model_options['model_function_wrapper'],prev)
        self.assertEqual(list(base.wrappers[pe.WrappersMP.OUTER_SAMPLE]),['existing'])
        self.assertTrue(all(shape[0]==2 for _,shape,_,_ in guider.calls))

    def test_reroll_failure_clears_previous_receipt(self):
        _,model,prepared,segment,original,receipt=self.setup_run()
        with mock.patch.object(protection,'_current_source'):
            run(model,prepared)
            self.assertTrue(receipt.complete)
            with self.assertRaisesRegex(RuntimeError,'sampler failed'):run(model,prepared,fail=True)
            self.assertFalse(receipt.complete)
            self.assertFalse(receipt.accepted)
            run(model,prepared)
            with self.assertRaisesRegex(RuntimeError,'preview failed'):
                run(model,prepared,callback=lambda *a:(_ for _ in ()).throw(RuntimeError('preview failed')))
            self.assertFalse(receipt.complete)

    def test_anchor_take_change_before_sampling_fails(self):
        _,model,prepared,segment,original,receipt=self.setup_run()
        with mock.patch.object(protection,'_current_source',side_effect=ValueError('source changed')):
            with self.assertRaisesRegex(ValueError,'source changed'):run(model,prepared)
        self.assertFalse(receipt.complete)

    def test_context_windows_are_rejected_before_sampling(self):
        latent,segment,front=carried(); prepared,original=protection.prepare_latent(latent,segment,front)
        model=patcher();model.model_options['context_handler']=object()
        with self.assertRaisesRegex(ValueError,'Context Windows'):
            protection.patch_model(model,prepared,segment,original,front,{})

    def test_auto_policy_strips_unused_context_windows_on_short_continuing_clip(self):
        latent, segment, front = carried()
        base = patcher()
        handler = object()
        base.model_options['context_handler'] = handler
        base.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        with (mock.patch.object(protection, 'load_anchors', return_value=(front, front, descriptor)),
              mock.patch.object(protection, '_current_source')):
            model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(base, latent, segment).args
            self.assertIsNot(model, base)
            self.assertIs(base.model_options.get('context_handler'), handler)
            self.assertIn('h3c_context_windows', base.model_options)
            self.assertNotIn('context_handler', model.model_options)
            self.assertNotIn('h3c_context_windows', model.model_options)
            self.assertIn('Stripped unused Context Windows handler', info)
            outputs, _ = run(model, prepared, steps=4)
        self.assertTrue(owned.protection_receipt.complete)
        self.assertGreater(owned.protection_receipt.post_cfg_calls, 0)
        for output in outputs:
            self.assertTrue(torch.equal(output['samples'].tensors[0][:, :, :12], segment.carried_video))
            self.assertIn(disk_cache.content_digest(output['samples']), owned.protection_receipt.accepted)

    def test_auto_policy_strips_unused_context_windows_on_short_cut_memory_clip(self):
        from h3_continuity import nodes, timing
        tokens = timing.tokens_for_frames(90)
        video = torch.randn(1, 24, tokens, 4, 4)
        audio = torch.randn(1, 32, 2, timing.ticks_for_frames(90))
        latent = dict(samples=NestedTensor((video, audio)))
        front = torch.randn(1, 24, 1, 4, 4) * 0.4 + 0.5
        plan = nodes.SegmentPlan(None, 0, 0, 90, (4, 4), None, None,
                                 protection_source=dict(status='ready', mode='cut_memory', context_noise=False))
        base = patcher()
        handler = object()
        base.model_options['context_handler'] = handler
        descriptor = dict(method=protection.METHOD, mode='cut_memory', source_box='a', source_stamp=[1, 2])
        with (mock.patch.object(protection, 'load_anchors', return_value=(front, None, descriptor)),
              mock.patch.object(protection, '_current_source')):
            model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(base, latent, plan).args
            self.assertIs(base.model_options.get('context_handler'), handler)
            self.assertNotIn('context_handler', model.model_options)
            self.assertIn('Stripped unused Context Windows handler', info)
            outputs, _ = run(model, prepared, steps=4)
        self.assertTrue(owned.protection_receipt.complete)
        for output in outputs:
            self.assertIn(disk_cache.content_digest(output['samples']), owned.protection_receipt.accepted)

    def _carried_long(self, total_frames=413, context=39):
        from h3_continuity import latents, nodes, timing
        tokens = timing.tokens_for_frames(total_frames)
        video = torch.randn(1, 24, tokens, 4, 4)
        audio = torch.randn(1, 32, 2, timing.ticks_for_frames(total_frames))
        source = torch.randn(1, 24, timing.tokens_for_frames(192), 4, 4)
        sound = torch.randn(1, 32, 2, 320)
        latent, original, original_audio, ticks = latents.build_continuation(
            dict(samples=NestedTensor((video, audio))), source, sound, context, True, audio_feather=0)
        plan = nodes.SegmentPlan(None, context, ticks, total_frames, (4, 4), original, original_audio,
                                 protection_source=dict(status='ready', context_noise=False))
        return latent, plan, source[:, :, :1]

    def _run_windowed(self, model, prepared, *, steps=2, windows=None):
        """Simulate multi-window sampling: invokes evaluate, diffusion_model wrapper, double_block patches, and post_cfg."""
        from comfy.ldm.minimax.model import PackedLayout
        guider = CpuGuider(model)
        guider.set_cfg(1.0)
        base_outer = guider.outer_sample

        def windowed_outer(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                           disable_pbar=False, seed=None, latent_shapes=None):
            if guider.model_options.get('context_handler') is None:
                return base_outer(noise, latent_image, sampler, sigmas, denoise_mask=denoise_mask,
                                  callback=callback, disable_pbar=disable_pbar, seed=seed, latent_shapes=latent_shapes)
            core = guider.model_patcher.model
            core.latent_shapes = latent_shapes
            conditions = core._denoise_mask_values(denoise_mask, latent_shapes) if denoise_mask is not None else {}
            fn = guider.model_options.get('model_function_wrapper')
            x = core.process_latent_in(latent_image)
            full_v, full_a = comfy.utils.unpack_latents(x, latent_shapes)
            full_t = int(full_v.shape[2])
            win_list = windows or [
                types.SimpleNamespace(index_list=list(range(0, min(37, full_t)))),
                types.SimpleNamespace(index_list=list(range(max(0, full_t - 37), full_t))),
            ]
            t_opts_base = guider.model_options.get('transformer_options') or {}
            dm_wrappers = pe.get_all_wrappers(pe.WrappersMP.DIFFUSION_MODEL, guider.model_options, is_model_options=True)
            dit_patches = (t_opts_base.get('patches_replace') or {}).get('dit') or {}
            guider.window_evals = []

            for i, sigma in enumerate(sigmas[:-1]):
                for w in win_list:
                    idx = w.index_list
                    sub_v = full_v[:, :, idx].clone()
                    sub_a = full_a.clone()
                    sub_x, sub_shapes = comfy.utils.pack_latents((sub_v, sub_a))
                    sub_mask = conditions['denoise_mask'][:, :, idx].clone() if 'denoise_mask' in conditions else None
                    w_topts = dict(t_opts_base, sample_sigmas=sigmas, context_window=w)
                    c = dict(conditions, latent_shapes=sub_shapes, denoise_mask=sub_mask, transformer_options=w_topts)

                    def predict(xx, tt, **cc):
                        v_in, a_in = comfy.utils.unpack_latents(xx, cc['latent_shapes'])
                        t_o = cc.get('transformer_options') or {}
                        dm_exec = pe.WrapperExecutor.new_executor(
                            lambda x_pair, ts, ctx, to, **kw: (x_pair[0], x_pair[1], kw.get('denoise_mask')),
                            dm_wrappers,
                        )
                        v_eff, a_eff, m_eff = dm_exec.execute(
                            [v_in, a_in], tt * 1000.0, None, t_o, denoise_mask=cc.get('denoise_mask'))
                        layout = PackedLayout(2, int(v_eff.shape[2]), int(v_eff.shape[3]), int(v_eff.shape[4]), 2)
                        h = torch.randn(layout.seq_len, 16)
                        for (_, _bidx), patch in sorted(dit_patches.items()):
                            patch({'img': h, 'layout': layout, 'transformer_options': t_o},
                                  {'original_block': lambda a: a})
                        guider.window_evals.append((list(w.index_list), v_in.clone(), v_eff.clone(),
                                                    cc.get('denoise_mask'), m_eff))
                        return comfy.utils.pack_latents((v_eff, a_eff))[0]

                    pred = fn(predict, dict(input=sub_x, timestep=torch.full((sub_x.shape[0],), float(sigma)),
                                            c=c, cond_or_uncond=[0]))
                    assert pred.shape == sub_x.shape
                denoised = comfy.samplers.cfg_function(
                    core, x, torch.zeros_like(x), guider.cfg, x,
                    torch.full((x.shape[0],), float(sigma)), model_options=guider.model_options)
                guider.denoised_outputs.append(denoised.clone())
                if callback:
                    callback(i, x + 9, x, len(sigmas) - 1)
            return core.process_latent_out(x + 5)

        guider.outer_sample = windowed_outer
        noise = types.SimpleNamespace(
            seed=7,
            generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]),
        )
        with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
            result = SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1, 0, steps + 1), prepared)
        return result.args, guider

    def test_auto_policy_enables_windowed_protection_on_long_continuing_clip(self):
        latent, segment, front = self._carried_long(total_frames=413, context=39)
        base = patcher()
        base.model.diffusion_model.blocks = range(48)
        handler = object()
        base.model_options['context_handler'] = handler
        base.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        with (mock.patch.object(protection, 'load_anchors', return_value=(front, front, descriptor)),
              mock.patch.object(protection, '_current_source'),
              mock.patch('h3_continuity.learned_continuity.smooth_continuation_seam',
                         side_effect=lambda v, ctx_tok, **kw: v) as seam_spy):
            out_model, out_latent, out_segment, info = protection.H3C_ContinuityProtection.execute(
                base, latent, segment,
                feature_guard=0.55, tail_noise_aug=0.08, seam_adapter_strength=0.4,
                on_context_windows='auto',
            ).args
            self.assertIsNot(out_model, base)
            self.assertIs(base.model_options.get('context_handler'), handler)
            self.assertIs(out_model.model_options.get('context_handler'), handler)
            self.assertIn('windowed protection', info)
            self.assertIn('413-frame', info)
            self.assertIn('Feature guard', info)
            self.assertIn('Tail noise aug', info)
            self.assertIn('Seam adapter', info)
            outputs, guider = self._run_windowed(out_model, out_latent, steps=2)
        receipt = out_segment.protection_receipt
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.post_cfg_calls, 2)
        self.assertGreater(receipt.feature_guard_calls, 0)
        self.assertGreater(receipt.tail_noise_calls, 0)
        self.assertEqual(seam_spy.call_count, 1)
        self.assertIs(receipt.descriptor['windowed_protection'], True)
        self.assertEqual(receipt.descriptor['strength'], protection.DEFAULT_STRENGTH)
        self.assertIsNone(receipt.descriptor['attention_balance'])
        self.assertEqual(receipt.descriptor['feature_guard'], 0.55)
        self.assertEqual(receipt.descriptor['feature_guard_calls'], receipt.feature_guard_calls)
        self.assertEqual(receipt.descriptor['tail_noise_aug'], 0.08)
        self.assertEqual(receipt.descriptor['tail_noise_calls'], receipt.tail_noise_calls)
        self.assertEqual(receipt.descriptor['seam_adapter_strength'], 0.4)
        for output in outputs:
            self.assertTrue(torch.equal(output['samples'].tensors[0][:, :, :12], segment.carried_video))
            self.assertIn(disk_cache.content_digest(output['samples']), receipt.accepted)

    def test_downstream_context_windows_auto_strips_short_and_windows_long(self):
        from h3_continuity import nodes, timing, windows

        class FakeCore:
            @staticmethod
            def execute(model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                cloned = model.clone()
                cloned.model_options['context_handler'] = types.SimpleNamespace(
                    context_length=length, context_overlap=overlap,
                )
                return types.SimpleNamespace(args=(cloned,))

        # 1. 124-frame continuing clip: H3C_ContextWindows wired AFTER H3C_ContinuityProtection -> strips handler, full protection runs.
        latent_124, seg_124, front_124 = carried()
        base = patcher()
        base.model.diffusion_model.blocks = range(48)
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        with (mock.patch.object(windows, '_core', return_value=FakeCore),
              mock.patch.object(protection, 'load_anchors', return_value=(front_124, front_124, descriptor)),
              mock.patch.object(protection, '_current_source')):
            prot_model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
                base, latent_124, seg_124, on_context_windows='auto',
            ).args
            cw_model, _ = windows.H3C_ContextWindows.execute(
                prot_model, 124, 39, 'pyramid', True, False,
            ).args
            handler_ref = cw_model.model_options['context_handler']
            outputs, _ = run(cw_model, prepared, steps=3)
        # Caller's cw_model.model_options was never mutated.
        self.assertIs(cw_model.model_options.get('context_handler'), handler_ref)
        self.assertTrue(owned.protection_receipt.complete)
        self.assertGreater(owned.protection_receipt.post_cfg_calls, 0)
        self.assertIs(owned.protection_receipt.descriptor['windowed_protection'], False)
        for out in outputs:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], seg_124.carried_video))

        # 2. 124-frame cut_memory clip: H3C_ContextWindows wired AFTER -> strips handler, full x0 stabilization runs.
        cm_tokens = timing.tokens_for_frames(124)
        cm_latent = dict(samples=NestedTensor((
            torch.randn(1, 24, cm_tokens, 4, 4),
            torch.randn(1, 32, 2, timing.ticks_for_frames(124)),
        )))
        cm_plan = nodes.SegmentPlan(None, 0, 0, 124, (4, 4), None, None,
                                    protection_source=dict(status='ready', mode='cut_memory', context_noise=False))
        cm_desc = dict(method=protection.METHOD, mode='cut_memory', source_box='a', source_stamp=[1, 2])
        with (mock.patch.object(windows, '_core', return_value=FakeCore),
              mock.patch.object(protection, 'load_anchors', return_value=(front_124, None, cm_desc)),
              mock.patch.object(protection, '_current_source')):
            cm_prot, cm_prep, cm_owned, _ = protection.H3C_ContinuityProtection.execute(
                base, cm_latent, cm_plan, on_context_windows='auto',
            ).args
            cm_cw, _ = windows.H3C_ContextWindows.execute(cm_prot, 124, 39, 'pyramid', True, False).args
            run(cm_cw, cm_prep, steps=3)
        self.assertTrue(cm_owned.protection_receipt.complete)
        self.assertGreater(cm_owned.protection_receipt.post_cfg_calls, 0)
        self.assertIs(cm_owned.protection_receipt.descriptor['windowed_protection'], False)

        # 3. 413-frame continuing clip: H3C_ContextWindows wired AFTER -> switches to windowed protection at sampling time.
        latent_413, seg_413, front_413 = self._carried_long(total_frames=413, context=39)
        with (mock.patch.object(windows, '_core', return_value=FakeCore),
              mock.patch.object(protection, 'load_anchors', return_value=(front_413, front_413, descriptor)),
              mock.patch.object(protection, '_current_source'),
              mock.patch('h3_continuity.learned_continuity.smooth_continuation_seam',
                         side_effect=lambda v, ctx_tok, **kw: v) as seam_spy):
            prot_413, prep_413, owned_413, _ = protection.H3C_ContinuityProtection.execute(
                base, latent_413, seg_413,
                feature_guard=0.55, tail_noise_aug=0.08, seam_adapter_strength=0.35,
                on_context_windows='auto',
            ).args
            cw_413, _ = windows.H3C_ContextWindows.execute(
                prot_413, 124, 39, 'pyramid', True, False,
            ).args
            outputs_413, _ = self._run_windowed(cw_413, prep_413, steps=2)
        rec_413 = owned_413.protection_receipt
        self.assertTrue(rec_413.complete)
        self.assertEqual(rec_413.post_cfg_calls, 2)
        self.assertGreater(rec_413.feature_guard_calls, 0)
        self.assertGreater(rec_413.tail_noise_calls, 0)
        self.assertEqual(seam_spy.call_count, 1)
        self.assertIs(rec_413.descriptor['windowed_protection'], True)
        self.assertEqual(rec_413.descriptor['strength'], protection.DEFAULT_STRENGTH)
        self.assertEqual(rec_413.descriptor['seam_adapter_strength'], 0.35)
        for out in outputs_413:
            self.assertTrue(torch.equal(out['samples'].tensors[0][:, :, :12], seg_413.carried_video))

    def test_error_policy_rejects_context_windows_on_short_and_long_clips(self):
        from h3_continuity import windows

        class FakeCore:
            @staticmethod
            def execute(model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                cloned = model.clone()
                cloned.model_options['context_handler'] = types.SimpleNamespace(
                    context_length=length, context_overlap=overlap,
                )
                return types.SimpleNamespace(args=(cloned,))

        for frames in (124, 413):
            with self.subTest(order='upstream', frames=frames):
                latent, segment, _ = self._carried_long(total_frames=frames, context=39) if frames > 124 else carried()
                base = patcher()
                base.model_options['context_handler'] = object()
                base.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
                with self.assertRaisesRegex(ValueError, 'on_context_windows="auto"'):
                    protection.H3C_ContinuityProtection.execute(
                        base, latent, segment, on_context_windows='error',
                    )
            with self.subTest(order='downstream', frames=frames):
                latent, segment, front = self._carried_long(total_frames=frames, context=39) if frames > 124 else carried()
                base = patcher()
                descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
                with (mock.patch.object(windows, '_core', return_value=FakeCore),
                      mock.patch.object(protection, 'load_anchors', return_value=(front, front, descriptor)),
                      mock.patch.object(protection, '_current_source')):
                    prot_model, prepared, _, _ = protection.H3C_ContinuityProtection.execute(
                        base, latent, segment, on_context_windows='error',
                    ).args
                    cw_model, _ = windows.H3C_ContextWindows.execute(
                        prot_model, 124, 39, 'pyramid', True, False,
                    ).args
                    with self.assertRaisesRegex(ValueError, 'on_context_windows="auto"'):
                        run(cw_model, prepared, steps=2)

    def test_window_aware_feature_guard_and_tail_noise_aug_respect_global_indices(self):
        from comfy.ldm.minimax.model import PackedLayout
        torch.manual_seed(91)
        prefix_steps = 6
        window_t = 10
        hp, wp = 4, 4
        frame_tokens = hp * wp
        layout = PackedLayout(2, window_t, hp * 2, wp * 2, 2)
        va, vb, _ = next(s for s in layout.segments if s[2] == 'video')
        base_h = torch.randn(layout.seq_len, 16) * 0.2
        grid = torch.zeros(window_t, hp, wp, 16)
        grid[:, ::2, ::2, :] = 1.5
        grid[:, 1::2, 1::2, :] = 1.5
        base_h[va:vb] += grid.reshape(window_t * frame_tokens, 16)

        # Window 0: global [0..9] -> only local [0..5] damped, local [6..9] untouched, exact match to unwindowed.
        h_unwin = base_h.clone()
        h_unwin_out, app_unwin = protection._damp_context_tokens_hf(h_unwin, layout, prefix_steps=prefix_steps, strength=0.8)
        self.assertTrue(app_unwin)

        w0 = types.SimpleNamespace(index_list=list(range(0, window_t)))
        h_w0 = base_h.clone()
        h_w0_out, app_w0 = protection._damp_context_tokens_hf(
            h_w0, layout, prefix_steps=prefix_steps, strength=0.8, context_window=w0)
        self.assertTrue(app_w0)
        self.assertTrue(torch.allclose(h_w0_out, h_unwin_out, atol=1e-6))
        self.assertTrue(torch.equal(h_w0_out[va + prefix_steps * frame_tokens:], base_h[va + prefix_steps * frame_tokens:]))

        # Overlapping window: global [4..13] -> only local [0..1] (global 4..5) damped using global taper 4/5, 5/5.
        w_ov = types.SimpleNamespace(index_list=list(range(4, 4 + window_t)))
        h_ov = base_h.clone()
        h_ov_out, app_ov = protection._damp_context_tokens_hf(
            h_ov, layout, prefix_steps=prefix_steps, strength=0.8, context_window=w_ov)
        self.assertTrue(app_ov)
        self.assertFalse(torch.equal(h_ov_out[va:va + 2 * frame_tokens], base_h[va:va + 2 * frame_tokens]))
        self.assertTrue(torch.equal(h_ov_out[va + 2 * frame_tokens:], base_h[va + 2 * frame_tokens:]))

        # Later window: global [10..19] -> no prefix tokens, completely untouched.
        w_late = types.SimpleNamespace(index_list=list(range(10, 10 + window_t)))
        h_late = base_h.clone()
        h_late_out, app_late = protection._damp_context_tokens_hf(
            h_late, layout, prefix_steps=prefix_steps, strength=0.8, context_window=w_late)
        self.assertFalse(app_late)
        self.assertTrue(torch.equal(h_late_out, base_h))

        # Malformed / third-party context_window objects safely skip without crashing or mutating tokens.
        for bad_w in (
            object(),
            types.SimpleNamespace(index_list=None),
            types.SimpleNamespace(index_list=[0, 1]),
            types.SimpleNamespace(index_list=['x'] * window_t),
            types.SimpleNamespace(index_list=[-1] + list(range(1, window_t))),
            types.SimpleNamespace(index_list=list(range(window_t)), causal_anchor_index=0),
        ):
            h_bad = base_h.clone()
            h_bad_out, app_bad = protection._damp_context_tokens_hf(
                h_bad, layout, prefix_steps=prefix_steps, strength=0.8, context_window=bad_w)
            self.assertFalse(app_bad)
            self.assertTrue(torch.equal(h_bad_out, base_h))

        # Window-aware tail_noise_aug tests.
        clean_prefix = torch.randn(1, 24, prefix_steps, 4, 4)
        vx = torch.randn(1, 24, window_t, 4, 4)
        dmask_w0 = torch.ones(1, 1, window_t, 4, 4)
        dmask_w0[:, :, :prefix_steps] = 0.0
        v_w0, m_w0, aug_w0 = protection._apply_tail_noise_aug(
            vx, dmask_w0, clean_prefix, prefix_steps, 0.5, 0.10, 42, {}, context_window=w0)
        self.assertTrue(aug_w0)
        self.assertFalse(torch.equal(v_w0[:, :, :prefix_steps], vx[:, :, :prefix_steps]))
        self.assertTrue(torch.equal(v_w0[:, :, prefix_steps:], vx[:, :, prefix_steps:]))
        self.assertTrue(bool((m_w0[:, :, prefix_steps:] == 1.0).all()))

        # Overlapping window [4..13]: only local [0..1] augmented using global schedule slots [4, 5].
        dmask_ov = torch.ones(1, 1, window_t, 4, 4)
        dmask_ov[:, :, :2] = 0.0
        v_ov, m_ov, aug_ov = protection._apply_tail_noise_aug(
            vx, dmask_ov, clean_prefix, prefix_steps, 0.5, 0.10, 42, {}, context_window=w_ov)
        self.assertTrue(aug_ov)
        self.assertFalse(torch.equal(v_ov[:, :, :2], vx[:, :, :2]))
        self.assertTrue(torch.equal(v_ov[:, :, 2:], vx[:, :, 2:]))
        expected_ov_sigma = protection.tail_noise_aug_schedule(prefix_steps, 0.10)[4:6].clamp(max=0.5)
        expected_ov_mask = (expected_ov_sigma / 0.5).clamp(max=1.0).view(1, 1, 2, 1, 1).expand_as(m_ov[:, :, :2])
        self.assertTrue(torch.allclose(m_ov[:, :, :2], expected_ov_mask, atol=1e-5))

        # Later window [10..19]: untouched.
        dmask_late = torch.zeros(1, 1, window_t, 4, 4)
        v_late, m_late, aug_late = protection._apply_tail_noise_aug(
            vx, dmask_late, clean_prefix, prefix_steps, 0.5, 0.10, 42, {}, context_window=w_late)
        self.assertFalse(aug_late)
        self.assertTrue(torch.equal(v_late, vx))
        self.assertTrue(torch.equal(m_late, dmask_late))

        # Malformed context_window skips tail_noise_aug safely.
        for bad_w in (object(), types.SimpleNamespace(index_list=[0, 1]), types.SimpleNamespace(index_list=list(range(window_t)), causal_anchor_index=0)):
            v_bad, m_bad, aug_bad = protection._apply_tail_noise_aug(
                vx, dmask_w0, clean_prefix, prefix_steps, 0.5, 0.10, 42, {}, context_window=bad_w)
            self.assertFalse(aug_bad)
            self.assertTrue(torch.equal(v_bad, vx))

        # Non-5D denoise_mask skips tail_noise_aug safely (both windowed and unwindowed).
        dmask_4d = torch.zeros(1, 1, window_t, 4)
        for cw_arg in (None, w0):
            v_4d, m_4d, aug_4d = protection._apply_tail_noise_aug(
                vx, dmask_4d, clean_prefix, prefix_steps, 0.5, 0.10, 42, {}, context_window=cw_arg)
            self.assertFalse(aug_4d)
            self.assertTrue(torch.equal(v_4d, vx))
            self.assertIs(m_4d, dmask_4d)

        # Non-contiguous local_positions (wrapped index_list) and non-contiguous base_h write back cleanly.
        w_wrap = types.SimpleNamespace(index_list=[10, 11, 0, 1, 2, 3, 4, 5, 6, 7])
        h_wrap_contig = base_h.clone()
        h_wrap_contig_out, app_wc = protection._damp_context_tokens_hf(
            h_wrap_contig, layout, prefix_steps=prefix_steps, strength=0.8, context_window=w_wrap)
        self.assertTrue(app_wc)
        # Local 0, 1 (global 10, 11) and local 8, 9 (global 6, 7) must be untouched.
        self.assertTrue(torch.equal(h_wrap_contig_out[va:va + 2 * frame_tokens], base_h[va:va + 2 * frame_tokens]))
        self.assertTrue(torch.equal(h_wrap_contig_out[va + 8 * frame_tokens:vb], base_h[va + 8 * frame_tokens:vb]))
        # Local 2..7 (global 0..5) must be damped.
        self.assertFalse(torch.equal(h_wrap_contig_out[va + 2 * frame_tokens:va + 8 * frame_tokens],
                                     base_h[va + 2 * frame_tokens:va + 8 * frame_tokens]))

        # Non-contiguous base_h (transposed layout view) must NOT silently discard damping.
        h_noncontig = base_h.clone().t().contiguous().t()
        self.assertFalse(h_noncontig.is_contiguous())
        self.assertFalse(h_noncontig[va:vb].is_contiguous())
        h_nc_out, app_nc = protection._damp_context_tokens_hf(
            h_noncontig, layout, prefix_steps=prefix_steps, strength=0.8, context_window=w_wrap)
        self.assertTrue(app_nc)
        self.assertTrue(torch.allclose(h_nc_out, h_wrap_contig_out, atol=1e-6))
        self.assertFalse(torch.equal(h_nc_out[va + 2 * frame_tokens:va + 8 * frame_tokens],
                                     base_h[va + 2 * frame_tokens:va + 8 * frame_tokens]))

        # Non-contiguous base_h with contiguous prefix also writes back cleanly.
        h_nc_c = base_h.clone().t().contiguous().t()
        self.assertFalse(h_nc_c.is_contiguous())
        h_nc_c_out, app_nc_c = protection._damp_context_tokens_hf(
            h_nc_c, layout, prefix_steps=prefix_steps, strength=0.8, context_window=w0)
        self.assertTrue(app_nc_c)
        self.assertTrue(torch.allclose(h_nc_c_out, h_w0_out, atol=1e-6))

    def test_downstream_real_minimax_cw_node_strips_model_patcher_wrappers_on_single_window(self):
        from comfy_extras.nodes_context_windows import MiniMaxH3ContextWindowsNode
        latent_124, seg_124, front_124 = carried()
        base = patcher()
        base.model.diffusion_model.blocks = range(48)
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        seen_during_outer = []

        with (mock.patch.object(protection, 'load_anchors', return_value=(front_124, front_124, descriptor)),
              mock.patch.object(protection, '_current_source')):
            prot_model, prepared, owned, _ = protection.H3C_ContinuityProtection.execute(
                base, latent_124, seg_124, on_context_windows='auto',
            ).args
            cw_model = MiniMaxH3ContextWindowsNode.execute(prot_model, 124, 39, 'pyramid', True, False).args[0]
            self.assertIn('ContextWindows_sampler_sample', cw_model.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}))
            self.assertIn('ContextWindows_prepare_sampling', cw_model.wrappers.get(pe.WrappersMP.PREPARE_SAMPLING, {}))
            handler_ref = cw_model.model_options['context_handler']

            guider = CpuGuider(cw_model)
            orig_outer = guider.outer_sample

            def spy_outer(*a, **kw):
                mp = guider.model_patcher
                seen_during_outer.append((
                    'context_handler' in guider.model_options,
                    'context_handler' in mp.model_options,
                    'ContextWindows_sampler_sample' in mp.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}),
                    'ContextWindows_prepare_sampling' in mp.wrappers.get(pe.WrappersMP.PREPARE_SAMPLING, {}),
                ))
                return orig_outer(*a, **kw)

            guider.outer_sample = spy_outer
            noise = types.SimpleNamespace(
                seed=7,
                generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]),
            )
            with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1, 0, 4), prepared)

        # During outer_sample, both model_options and model_patcher.wrappers were stripped of ContextWindows_*.
        self.assertEqual(seen_during_outer, [(False, False, False, False)])
        # After sampling, guider and caller's cw_model remain completely unmutated.
        self.assertIs(guider.model_patcher, cw_model)
        self.assertIs(cw_model.model_options.get('context_handler'), handler_ref)
        self.assertIn('ContextWindows_sampler_sample', cw_model.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}))
        self.assertIn('ContextWindows_prepare_sampling', cw_model.wrappers.get(pe.WrappersMP.PREPARE_SAMPLING, {}))
        self.assertTrue(owned.protection_receipt.complete)
        self.assertGreater(owned.protection_receipt.post_cfg_calls, 0)
        self.assertIs(owned.protection_receipt.descriptor['windowed_protection'], False)

        # Fallback: when guider.model_options lacks context_handler but guider.model_patcher.model_options has it.
        seen_fallback = []
        with mock.patch.object(protection, '_current_source'):
            guider2 = CpuGuider(cw_model)
            guider2.model_options = dict(guider2.model_options)
            guider2.model_options.pop('context_handler', None)
            orig_outer2 = guider2.outer_sample

            def spy_outer2(*a, **kw):
                mp = guider2.model_patcher
                seen_fallback.append((
                    'context_handler' in mp.model_options,
                    'ContextWindows_sampler_sample' in mp.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}),
                    'ContextWindows_prepare_sampling' in mp.wrappers.get(pe.WrappersMP.PREPARE_SAMPLING, {}),
                ))
                return orig_outer2(*a, **kw)

            guider2.outer_sample = spy_outer2
            with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                SamplerCustomAdvanced.execute(noise, guider2, object(), torch.linspace(1, 0, 4), prepared)
        self.assertEqual(seen_fallback, [(False, False, False)])
        self.assertIs(guider2.model_patcher, cw_model)
        self.assertIn('ContextWindows_sampler_sample', cw_model.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}))

    def test_windowed_mode_stabilizes_refs_and_multi_window_cut_memory_activates_when_strength_positive(self):
        from h3_continuity import nodes, timing
        torch.manual_seed(413)
        cm_tokens = timing.tokens_for_frames(413)
        cm_latent = dict(samples=NestedTensor((
            torch.randn(1, 24, cm_tokens, 4, 4),
            torch.randn(1, 32, 2, timing.ticks_for_frames(413)),
        )))
        cm_plan = nodes.SegmentPlan(None, 0, 0, 413, (4, 4), None, None,
                                    protection_source=dict(status='ready', mode='cut_memory', context_noise=False))
        front_anchor = torch.randn(1, 24, 1, 4, 4) * 0.5
        cm_desc = dict(method=protection.METHOD, mode='cut_memory', source_box='a', source_stamp=[1, 2])

        # 1. Multi-window cut_memory clip with strength=0.0 passes through cleanly, preserving DiskCache.
        base_zero = patcher()
        base_zero.model_options['context_handler'] = object()
        base_zero.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        out_m, out_lat, out_seg, info = protection.H3C_ContinuityProtection.execute(
            base_zero, cm_latent, cm_plan, strength=0.0, on_context_windows='auto',
        ).args
        self.assertIs(out_m, base_zero)
        self.assertIs(out_lat, cm_latent)
        self.assertIs(out_seg, cm_plan)
        self.assertIsNone(out_seg.protection_receipt)
        self.assertNotIn(protection.RECEIPT_KEY, out_lat)
        self.assertIn('passed through with warning', info)
        self.assertIn('strength=0.0', info)
        self.assertIn('Disk sampling cache preserved', info)

        # 2. Multi-window cut_memory clip with strength=0.70 enters windowed protection, runs post_cfg x0 + ref stabilization.
        base_cm = patcher()
        base_cm.model.diffusion_model.blocks = range(48)
        base_cm.model_options['context_handler'] = object()
        base_cm.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        cm_ref = torch.randn(1, 24, 5, 4, 4) * 3.0 + 4.0
        cm_seen_refs = []
        with (mock.patch.object(protection, 'load_anchors', return_value=(front_anchor, None, cm_desc)),
              mock.patch.object(protection, '_current_source')):
            cm_model, cm_prep, cm_owned, cm_info = protection.H3C_ContinuityProtection.execute(
                base_cm, cm_latent, cm_plan, strength=0.70, on_context_windows='auto',
            ).args
            self.assertIsNot(cm_model, base_cm)
            self.assertIn('windowed protection', cm_info)
            self.assertIn('full-tensor x0 & reference stabilization', cm_info)
            fn = cm_model.model_options['model_function_wrapper']
            guider = CpuGuider(cm_model)
            guider.set_cfg(1.0)
            core = cm_model.model

            def windowed_outer_cm(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                                  disable_pbar=False, seed=None, latent_shapes=None):
                core.latent_shapes = latent_shapes
                x = core.process_latent_in(latent_image)
                vx, ax = protection._streams(x, latent_shapes)
                sub_v = vx[:, :, :10]
                sub_a = ax[..., :timing.ticks_for_frames(timing.frames_for_tokens(10))]
                sub_x, sub_shapes = comfy.utils.pack_latents((sub_v, sub_a))
                w0 = types.SimpleNamespace(index_list=list(range(10)))
                payload = {
                    'refs': [{'latent': cm_ref, 'h3c_memory': True, 'kind': 'video'}],
                    'keyframes': [],
                    'cond_video_latents': [cm_ref],
                }
                for sigma in sigmas[:-1]:
                    def predict(xx, tt, **cc):
                        cm_seen_refs.append(cc['minimax_payload']['cond_video_latents'][0])
                        return xx.clone()
                    fn(predict, dict(
                        input=sub_x,
                        timestep=torch.full((sub_x.shape[0],), float(sigma)),
                        c=dict(latent_shapes=sub_shapes, minimax_payload=payload,
                               transformer_options={'context_window': w0}),
                        cond_or_uncond=[0],
                    ))
                    comfy.samplers.cfg_function(
                        core, x, torch.zeros_like(x), guider.cfg, x,
                        torch.full((x.shape[0],), float(sigma)), model_options=guider.model_options)
                return core.process_latent_out(x)

            guider.outer_sample = windowed_outer_cm
            noise = types.SimpleNamespace(
                seed=7,
                generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]),
            )
            with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                cm_out_lat, _ = SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1, 0, 3), cm_prep).args

        self.assertEqual(len(cm_seen_refs), 2)
        self.assertFalse(torch.equal(cm_seen_refs[0], cm_ref))
        # Cached in ref_cache across repeated evaluations with identical ref object/shape.
        self.assertIs(cm_seen_refs[0], cm_seen_refs[1])
        cm_rec = cm_owned.protection_receipt
        self.assertTrue(cm_rec.complete)
        self.assertEqual(cm_rec.post_cfg_calls, 2)
        self.assertEqual(cm_rec.descriptor['strength'], 0.70)
        self.assertIs(cm_rec.descriptor['windowed_protection'], True)
        self.assertIsNone(cm_rec.descriptor['attention_balance'])
        self.assertIn(disk_cache.content_digest(cm_out_lat['samples']), cm_rec.accepted)

        # 3. In windowed continuation mode, evaluate() stabilizes h3c_memory refs and caches them in ref_cache.
        latent_413, seg_413, front_413 = self._carried_long(total_frames=413, context=39)
        base2 = patcher()
        base2.model.diffusion_model.blocks = range(48)
        base2.model_options['context_handler'] = object()
        base2.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        ref_latent = torch.randn(1, 24, 5, 4, 4) * 3.0 + 4.0
        seen_refs = []

        with (mock.patch.object(protection, 'load_anchors', return_value=(front_413, front_413, descriptor)),
              mock.patch.object(protection, '_current_source')):
            out_model, out_latent, out_segment, _ = protection.H3C_ContinuityProtection.execute(
                base2, latent_413, seg_413, strength=0.70, on_context_windows='auto',
            ).args
            fn = out_model.model_options['model_function_wrapper']
            guider = CpuGuider(out_model)
            core = out_model.model

            def windowed_outer_with_refs(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                                         disable_pbar=False, seed=None, latent_shapes=None):
                x = latent_image
                vx, ax = protection._streams(x, latent_shapes)
                sub_v = vx[:, :, :10]
                sub_a = ax[..., :timing.ticks_for_frames(timing.frames_for_tokens(10))]
                sub_x, sub_shapes = comfy.utils.pack_latents((sub_v, sub_a))
                w0 = types.SimpleNamespace(index_list=list(range(10)))
                payload = {
                    'refs': [{'latent': ref_latent, 'h3c_memory': True, 'kind': 'video'}],
                    'keyframes': [],
                    'cond_video_latents': [ref_latent],
                }
                for sigma in sigmas[:-1]:
                    def predict(xx, tt, **cc):
                        seen_refs.append(cc['minimax_payload']['cond_video_latents'][0])
                        return xx.clone()

                    fn(predict, dict(
                        input=sub_x,
                        timestep=torch.full((sub_x.shape[0],), float(sigma)),
                        c=dict(latent_shapes=sub_shapes, minimax_payload=payload,
                               transformer_options={'context_window': w0}),
                        cond_or_uncond=[0],
                    ))
                return core.process_latent_out(x)

            guider.outer_sample = windowed_outer_with_refs
            noise = types.SimpleNamespace(
                seed=7,
                generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]),
            )
            with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1, 0, 3), out_latent)

        self.assertEqual(len(seen_refs), 2)
        self.assertFalse(torch.equal(seen_refs[0], ref_latent))
        self.assertIs(seen_refs[0], seen_refs[1])
        self.assertEqual(out_segment.protection_receipt.descriptor['strength'], 0.70)
        self.assertIs(out_segment.protection_receipt.descriptor['windowed_protection'], True)

    def test_windowed_ref_cache_preserves_per_window_keyframes_and_sliced_refs(self):
        import gc
        from h3_continuity import timing
        torch.manual_seed(575)
        latent_413, seg_413, front_413 = self._carried_long(total_frames=413, context=39)
        base = patcher()
        base.model.diffusion_model.blocks = range(48)
        base.model_options['context_handler'] = object()
        base.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])

        # Distinct per-window keyframes (with different latent_t) and distinct per-window user @video slices,
        # sharing the same h3c_memory ref tensor at the same index (kf_count=1, user ref=1, h3c_memory at idx=2).
        kf_w0 = torch.randn(1, 24, 1, 4, 4) + 1.0
        kf_w1 = torch.randn(1, 24, 2, 4, 4) - 2.0
        user_vid_w0 = torch.randn(1, 24, 3, 4, 4) + 3.0
        user_vid_w1 = torch.randn(1, 24, 3, 4, 4) - 4.0
        shared_mem_ref = torch.randn(1, 24, 5, 4, 4) * 3.0 + 4.0

        # Ephemeral per-window sliced h3c_memory refs (same shape, distinct spatial content, GC'd between windows).
        full_mem_source = torch.cat([
            torch.randn(1, 24, 4, 4, 4) * 2.0 + 3.0,
            torch.randn(1, 24, 4, 4, 4) * 2.0 - 3.0,
        ], dim=2)
        seen_by_window = []
        seen_sliced = []

        with (mock.patch.object(protection, 'load_anchors', return_value=(front_413, front_413, descriptor)),
              mock.patch.object(protection, '_current_source')):
            out_model, out_latent, out_segment, _ = protection.H3C_ContinuityProtection.execute(
                base, latent_413, seg_413, strength=0.70, on_context_windows='auto',
            ).args
            fn = out_model.model_options['model_function_wrapper']
            guider = CpuGuider(out_model)
            core = out_model.model

            def multi_window_outer(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                                   disable_pbar=False, seed=None, latent_shapes=None):
                x = latent_image
                vx, ax = protection._streams(x, latent_shapes)
                sub_v = vx[:, :, :10]
                sub_a = ax[..., :timing.ticks_for_frames(timing.frames_for_tokens(10))]
                sub_x, sub_shapes = comfy.utils.pack_latents((sub_v, sub_a))
                w0 = types.SimpleNamespace(index_list=list(range(10)))
                w1 = types.SimpleNamespace(index_list=list(range(10, 20)))

                sigma = float(sigmas[0])
                # 1. Window 0 & Window 1 with distinct keyframes/user @video refs + shared h3c_memory ref.
                for win, kf_t, u_ref in ((w0, kf_w0, user_vid_w0), (w1, kf_w1, user_vid_w1)):
                    payload = {
                        'keyframes': [{'latent': kf_t}],
                        'refs': [
                            {'latent': u_ref, 'kind': 'video'},
                            {'latent': shared_mem_ref, 'h3c_memory': True, 'kind': 'video'},
                        ],
                        'cond_video_latents': [kf_t, u_ref, shared_mem_ref],
                    }

                    def predict(xx, tt, **cc):
                        seen_by_window.append(list(cc['minimax_payload']['cond_video_latents']))
                        return xx.clone()

                    fn(predict, dict(
                        input=sub_x,
                        timestep=torch.full((sub_x.shape[0],), sigma),
                        c=dict(latent_shapes=sub_shapes, minimax_payload=payload,
                               transformer_options={'context_window': win}),
                        cond_or_uncond=[0],
                    ))

                # 2. Ephemeral per-window sliced h3c_memory refs (same shape, GC'd between windows).
                for slice_start, win in ((0, w0), (4, w1)):
                    ephemeral_slice = full_mem_source[:, :, slice_start:slice_start + 4].clone()
                    payload = {
                        'keyframes': [],
                        'refs': [{'latent': ephemeral_slice, 'h3c_memory': True, 'kind': 'video'}],
                        'cond_video_latents': [ephemeral_slice],
                    }

                    def predict_slice(xx, tt, **cc):
                        seen_sliced.append(cc['minimax_payload']['cond_video_latents'][0].clone())
                        return xx.clone()

                    fn(predict_slice, dict(
                        input=sub_x,
                        timestep=torch.full((sub_x.shape[0],), sigma),
                        c=dict(latent_shapes=sub_shapes, minimax_payload=payload,
                               transformer_options={'context_window': win}),
                        cond_or_uncond=[0],
                    ))
                    del ephemeral_slice, payload
                    gc.collect()

                # 3. Same tensor values cast to different dtype must not collide in ref_cache.
                fp16_ref = shared_mem_ref.to(dtype=torch.float16)
                payload_fp16 = {
                    'keyframes': [],
                    'refs': [{'latent': fp16_ref, 'h3c_memory': True, 'kind': 'video'}],
                    'cond_video_latents': [fp16_ref],
                }
                fn(lambda xx, tt, **cc: (seen_sliced.append(cc['minimax_payload']['cond_video_latents'][0]), xx.clone())[1],
                   dict(
                       input=sub_x,
                       timestep=torch.full((sub_x.shape[0],), sigma),
                       c=dict(latent_shapes=sub_shapes, minimax_payload=payload_fp16,
                              transformer_options={'context_window': w0}),
                       cond_or_uncond=[0],
                   ))
                return core.process_latent_out(x)

            guider.outer_sample = multi_window_outer
            noise = types.SimpleNamespace(
                seed=7,
                generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]),
            )
            with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1, 0, 3), out_latent)

        # Window 0 and Window 1 must retain their own keyframes and user @video refs untouched,
        # while sharing the single cached stabilized h3c_memory ref tensor.
        self.assertEqual(len(seen_by_window), 2)
        self.assertIs(seen_by_window[0][0], kf_w0)
        self.assertIs(seen_by_window[0][1], user_vid_w0)
        self.assertIs(seen_by_window[1][0], kf_w1)
        self.assertIs(seen_by_window[1][1], user_vid_w1)
        self.assertEqual(tuple(seen_by_window[1][0].shape), tuple(kf_w1.shape))
        self.assertFalse(torch.equal(seen_by_window[0][2], shared_mem_ref))
        self.assertIs(seen_by_window[0][2], seen_by_window[1][2])

        # Ephemeral per-window sliced h3c_memory refs must not reuse stale cache entries across windows.
        self.assertEqual(len(seen_sliced), 3)
        self.assertFalse(torch.allclose(seen_sliced[0], seen_sliced[1]))
        self.assertEqual(seen_sliced[2].dtype, torch.float16)

    def test_post_cfg_safely_bypasses_sub_window_tensors(self):
        from h3_continuity import timing
        latent_413, seg_413, front_413 = self._carried_long(total_frames=413, context=39)
        base = patcher()
        base.model.diffusion_model.blocks = range(48)
        base.model_options['context_handler'] = object()
        base.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        returned_packed = []
        returned_nested = []

        with (mock.patch.object(protection, 'load_anchors', return_value=(front_413, front_413, descriptor)),
              mock.patch.object(protection, '_current_source')):
            out_model, out_latent, out_segment, _ = protection.H3C_ContinuityProtection.execute(
                base, latent_413, seg_413, strength=0.70, on_context_windows='auto',
            ).args
            guider = CpuGuider(out_model)
            guider.set_cfg(1.0)
            core = out_model.model
            fn = out_model.model_options['model_function_wrapper']
            post_cfg_fns = out_model.model_options.get('sampler_post_cfg_function') or []
            self.assertTrue(post_cfg_fns)

            def sub_window_post_cfg_outer(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                                          disable_pbar=False, seed=None, latent_shapes=None):
                core.latent_shapes = latent_shapes
                x = core.process_latent_in(latent_image)
                vx, ax = protection._streams(x, latent_shapes)
                # Sub-window shorter than ctx_tok=12 to verify ctx_tok slicing is never attempted.
                sub_v = vx[:, :, :6].clone()
                sub_a = ax[..., :timing.ticks_for_frames(timing.frames_for_tokens(6))].clone()
                sub_x, sub_shapes = comfy.utils.pack_latents((sub_v, sub_a))
                sub_nested = NestedTensor((sub_v, sub_a))
                w0 = types.SimpleNamespace(index_list=list(range(6)))
                for sigma in sigmas[:-1]:
                    fn(lambda xx, tt, **cc: xx.clone(), dict(
                        input=sub_x,
                        timestep=torch.full((sub_x.shape[0],), float(sigma)),
                        c=dict(latent_shapes=sub_shapes, transformer_options={'context_window': w0}),
                        cond_or_uncond=[0],
                    ))
                    # Pass sub-window packed tensor and sub-window NestedTensor to post_cfg.
                    for pfn in post_cfg_fns:
                        returned_packed.append(pfn({'denoised': sub_x, 'sigma': torch.tensor([float(sigma)]), 'model': core}))
                        returned_nested.append(pfn({'denoised': sub_nested, 'sigma': torch.tensor([float(sigma)]), 'model': core}))
                return core.process_latent_out(x)

            guider.outer_sample = sub_window_post_cfg_outer
            noise = types.SimpleNamespace(
                seed=7,
                generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]),
            )
            with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1, 0, 3), out_latent)

        self.assertEqual(out_segment.protection_receipt.post_cfg_calls, 0)
        self.assertEqual(len(returned_packed), 2)
        self.assertEqual(len(returned_nested), 2)

    def test_validate_cached_receipt_rejects_legacy_zero_strength_windowed_receipt(self):
        latent_413, seg_413, front_413 = self._carried_long(total_frames=413, context=39)
        base = patcher()
        base.model.diffusion_model.blocks = range(48)
        base.model_options['context_handler'] = object()
        base.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])

        with (mock.patch.object(protection, 'load_anchors', return_value=(front_413, front_413, descriptor)),
              mock.patch.object(protection, '_current_source')):
            out_model, out_latent, out_segment, _ = protection.H3C_ContinuityProtection.execute(
                base, latent_413, seg_413, strength=0.70, on_context_windows='auto',
            ).args
            outputs, _ = self._run_windowed(out_model, out_latent, steps=2)
            saved_lat = outputs[0]
            payload = protection.serialize_receipt(out_segment.protection_receipt, saved_lat['samples'])
            # Matching windowed receipt validates cleanly.
            valid_rec = protection.deserialize_receipt(payload)
            validated = protection._validate_cached_receipt(out_segment, out_segment.protection_receipt, valid_rec, saved_lat)
            self.assertEqual(validated['strength'], 0.70)
            self.assertIs(validated['windowed_protection'], True)

            # Legacy windowed receipt with strength=0.0 is rejected when live strength > 0.
            import copy
            legacy_payload = copy.deepcopy(payload)
            legacy_payload['descriptor']['strength'] = 0.0
            legacy_rec = protection.deserialize_receipt(legacy_payload)
            with self.assertRaisesRegex(ValueError, 'does not match current protection settings'):
                protection._validate_cached_receipt(out_segment, out_segment.protection_receipt, legacy_rec, saved_lat)

    def test_multi_window_spatial_mask_computes_host_base_stats_and_restores_unmasked_region(self):
        from h3_continuity import latents, timing

        def make_long_spatial_clip():
            latent, seg, front = self._carried_long(total_frames=413, context=39)
            video, _ = latent['samples'].tensors
            ctx_tok = seg.carried_video.shape[2]
            total_tok = video.shape[2]
            h_lat, w_lat = video.shape[3], video.shape[4]
            base_video = torch.randn_like(video) * 0.5 + 0.2
            base_video[:, :, :ctx_tok] = seg.carried_video
            spatial_grid = torch.zeros((1, 1, total_tok, h_lat, w_lat), dtype=torch.float32)
            spatial_grid[:, :, ctx_tok:, :, w_lat // 2:] = 1.0
            latent = latents.apply_spatial_mask(
                latent, base_video, spatial_grid,
                edit_start_token=ctx_tok, edit_end_token=total_tok, node='H3 Timeline',
            )
            seg.timeline = {'patch': 'patch_spatial_mw', 'box': 'box_1', 'patch_kind': 'ai_chunk', 'has_spatial_mask': True}
            seg.protection_source['has_spatial_mask'] = True
            return latent, seg, front, base_video, ctx_tok, w_lat

        def run_windowed(model, prepared_lat):
            fn = model.model_options['model_function_wrapper']
            guider = CpuGuider(model)
            core = model.model

            def windowed_outer(noise, latent_image, sampler, sigmas, denoise_mask=None, callback=None,
                               disable_pbar=False, seed=None, latent_shapes=None):
                vx, ax = protection._streams(latent_image, latent_shapes)
                sub_v = vx[:, :, :10]
                sub_a = ax[..., :timing.ticks_for_frames(timing.frames_for_tokens(10))]
                sub_x, sub_shapes = comfy.utils.pack_latents((sub_v, sub_a))
                w0 = types.SimpleNamespace(index_list=list(range(10)))
                for sigma in sigmas[:-1]:
                    fn(lambda xx, tt, **cc: xx.clone(), dict(
                        input=sub_x,
                        timestep=torch.full((sub_x.shape[0],), float(sigma)),
                        c=dict(latent_shapes=sub_shapes, transformer_options={'context_window': w0}),
                        cond_or_uncond=[0],
                    ))
                mutated_v = vx + 5.0
                mutated = NestedTensor((mutated_v, ax)) if getattr(latent_image, 'is_nested', False) else comfy.utils.pack_latents((mutated_v, ax))[0]
                return core.process_latent_out(mutated)

            guider.outer_sample = windowed_outer
            noise = types.SimpleNamespace(
                seed=7,
                generate_noise=lambda lat: NestedTensor([torch.zeros_like(t) for t in lat['samples'].tensors]),
            )
            with mock.patch('latent_preview.prepare_callback', side_effect=lambda m, st, out: None):
                out_lat, _ = SamplerCustomAdvanced.execute(noise, guider, object(), torch.linspace(1, 0, 3), prepared_lat).args
            return out_lat

        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])

        # 1. Upstream H3C_ContextWindows: computes spatial_anc_stats / spatial_photo_targets at execute().
        lat_up, seg_up, front_up, base_up, ctx_tok, w_lat = make_long_spatial_clip()
        base_m_up = patcher()
        base_m_up.model.diffusion_model.blocks = range(48)
        base_m_up.model_options['context_handler'] = object()
        base_m_up.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
        with (mock.patch.object(protection, 'load_anchors', return_value=(front_up, front_up, descriptor)),
              mock.patch.object(protection, '_current_source'),
              mock.patch.object(protection, 'compute_phase_stats', wraps=protection.compute_phase_stats) as spy_stats,
              mock.patch.object(protection, '_compute_phase_rgb_photometric_targets',
                                wraps=protection._compute_phase_rgb_photometric_targets) as spy_photo):
            prot_up, prep_up, owned_up, _ = protection.H3C_ContinuityProtection.execute(
                base_m_up, lat_up, seg_up, strength=0.70, mode='photometric', on_context_windows='auto',
            ).args
            self.assertTrue(any(call.kwargs.get('spatial_mask') is not None for call in spy_stats.call_args_list))
            self.assertEqual(spy_photo.call_count, 1)
            out_up = run_windowed(prot_up, prep_up)

        desc_up = owned_up.protection_receipt.descriptor
        self.assertTrue(owned_up.protection_receipt.complete)
        self.assertIs(desc_up['windowed_protection'], True)
        self.assertEqual(desc_up['strength'], 0.70)
        self.assertIs(desc_up['spatial_mask'], True)
        self.assertEqual(desc_up['spatial_mask_reference'], 'host_base')
        out_vid_up = out_up['samples'].tensors[0]
        self.assertTrue(torch.equal(out_vid_up[:, :, :ctx_tok], base_up[:, :, :ctx_tok]))
        self.assertTrue(torch.equal(out_vid_up[:, :, ctx_tok:, :, :w_lat // 2], base_up[:, :, ctx_tok:, :, :w_lat // 2]))
        self.assertFalse(torch.equal(out_vid_up[:, :, ctx_tok:, :, w_lat // 2:], base_up[:, :, ctx_tok:, :, w_lat // 2:]))

        # 2. Downstream H3C_ContextWindows: switches to windowed at sample(), records host_base & strength, restores unmasked region.
        lat_dn, seg_dn, front_dn, base_dn, ctx_tok_dn, w_lat_dn = make_long_spatial_clip()
        base_m_dn = patcher()
        base_m_dn.model.diffusion_model.blocks = range(48)
        with (mock.patch.object(protection, 'load_anchors', return_value=(front_dn, front_dn, descriptor)),
              mock.patch.object(protection, '_current_source')):
            prot_dn, prep_dn, owned_dn, _ = protection.H3C_ContinuityProtection.execute(
                base_m_dn, lat_dn, seg_dn, strength=0.70, mode='full', on_context_windows='auto',
            ).args
            cw_dn = prot_dn.clone()
            cw_dn.model_options['context_handler'] = object()
            cw_dn.model_options['h3c_context_windows'] = {'context_length': 124, 'context_overlap': 39}
            out_dn = run_windowed(cw_dn, prep_dn)

        desc_dn = owned_dn.protection_receipt.descriptor
        self.assertTrue(owned_dn.protection_receipt.complete)
        self.assertIs(desc_dn['windowed_protection'], True)
        self.assertEqual(desc_dn['strength'], 0.70)
        self.assertIs(desc_dn['spatial_mask'], True)
        self.assertEqual(desc_dn['spatial_mask_reference'], 'host_base')
        out_vid_dn = out_dn['samples'].tensors[0]
        self.assertTrue(torch.equal(out_vid_dn[:, :, :ctx_tok_dn], base_dn[:, :, :ctx_tok_dn]))
        self.assertTrue(torch.equal(out_vid_dn[:, :, ctx_tok_dn:, :, :w_lat_dn // 2], base_dn[:, :, ctx_tok_dn:, :, :w_lat_dn // 2]))
        self.assertFalse(torch.equal(out_vid_dn[:, :, ctx_tok_dn:, :, w_lat_dn // 2:], base_dn[:, :, ctx_tok_dn:, :, w_lat_dn // 2:]))

    def test_strip_context_windows_removes_native_comfy_cw_wrappers_without_mutating_caller(self):
        from comfy_extras.nodes_context_windows import MiniMaxH3ContextWindowsNode
        base = patcher()
        cw_model = MiniMaxH3ContextWindowsNode.execute(base, 124, 39, 'pyramid', True, False).args[0]
        self.assertIn('ContextWindows_sampler_sample', cw_model.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}))
        self.assertIn('ContextWindows_prepare_sampling', cw_model.wrappers.get(pe.WrappersMP.PREPARE_SAMPLING, {}))
        stripped = protection._strip_context_windows(cw_model)
        self.assertNotIn('context_handler', stripped.model_options)
        self.assertNotIn('ContextWindows_sampler_sample', stripped.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}))
        self.assertNotIn('ContextWindows_prepare_sampling', stripped.wrappers.get(pe.WrappersMP.PREPARE_SAMPLING, {}))
        # Incoming cw_model was never mutated.
        self.assertIn('context_handler', cw_model.model_options)
        self.assertIn('ContextWindows_sampler_sample', cw_model.wrappers.get(pe.WrappersMP.SAMPLER_SAMPLE, {}))

    def test_segment_gated_context_windows_and_mixed_timeline_handoff(self):
        from h3_continuity import nodes, windows
        core_calls = []

        class FakeCore:
            @staticmethod
            def execute(model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                core_calls.append((length, overlap))
                cloned = model.clone()
                cloned.model_options['context_handler'] = types.SimpleNamespace(
                    context_length=length, context_overlap=overlap,
                )
                return types.SimpleNamespace(args=(cloned,))

        base = patcher()
        # 1. Long fresh clip (400f): H3C_ContextWindows applies windowing; H3C_ContinuityProtection passes through fresh.
        fresh_400 = nodes.SegmentPlan(None, 0, 0, 400, (4, 4), None, None)
        with mock.patch.object(windows, '_core', return_value=FakeCore):
            m_long, info_long = windows.H3C_ContextWindows.execute(
                base, 124, 39, 'pyramid', True, False, segment=fresh_400, min_frames=0,
            ).args
        self.assertEqual(len(core_calls), 1)
        self.assertNotIn('context_handler', base.model_options)
        self.assertIsNotNone(m_long.model_options.get('context_handler'))
        self.assertEqual(m_long.model_options.get('h3c_context_windows'), {'context_length': 124, 'context_overlap': 39})
        self.assertIn('124 frames', info_long)
        fresh_out = protection.H3C_ContinuityProtection.execute(m_long, {'samples': object()}, fresh_400).args
        self.assertIs(fresh_out[0], m_long)
        self.assertIn('Fresh clip', fresh_out[3])

        # 2. Short continuing clip (124f) with segment wired: H3C_ContextWindows skips; protection runs cleanly.
        latent, seg_124, front = carried()
        descriptor = dict(method=protection.METHOD, source_box='a', source_stamp=[1, 2])
        with (mock.patch.object(windows, '_core', return_value=FakeCore),
              mock.patch.object(protection, 'load_anchors', return_value=(front, front, descriptor)),
              mock.patch.object(protection, '_current_source')):
            m_short, info_short = windows.H3C_ContextWindows.execute(
                base, 124, 39, 'pyramid', True, False, segment=seg_124, min_frames=0,
            ).args
            self.assertEqual(len(core_calls), 1)
            self.assertIs(m_short, base)
            self.assertIn('skipped', info_short)
            self.assertIn('124-frame', info_short)
            prot_model, prepared, owned, prot_info = protection.H3C_ContinuityProtection.execute(
                m_short, latent, seg_124,
            ).args
            self.assertNotIn('Stripped unused Context Windows', prot_info)
            run(prot_model, prepared, steps=4)
        self.assertTrue(owned.protection_receipt.complete)

        # 3. min_frames threshold bypasses a 209-frame clip when min_frames=362.
        seg_209 = nodes.SegmentPlan(None, 39, 65, 209, (4, 4), front, None)
        with mock.patch.object(windows, '_core', return_value=FakeCore):
            m_thresh, info_thresh = windows.H3C_ContextWindows.execute(
                base, 124, 39, 'pyramid', True, False, segment=seg_209, min_frames=362,
            ).args
        self.assertEqual(len(core_calls), 1)
        self.assertIs(m_thresh, base)
        self.assertIn('<= min_frames 362', info_thresh)

        # 4. Existing workflow without segment wired into H3C_ContextWindows: protection strips handler for 124f clip.
        with (mock.patch.object(windows, '_core', return_value=FakeCore),
              mock.patch.object(protection, 'load_anchors', return_value=(front, front, descriptor)),
              mock.patch.object(protection, '_current_source')):
            m_unwired, _ = windows.H3C_ContextWindows.execute(
                base, 124, 39, 'pyramid', True, False,
            ).args
            self.assertEqual(len(core_calls), 2)
            self.assertIsNotNone(m_unwired.model_options.get('context_handler'))
            prot_model2, prepared2, owned2, prot_info2 = protection.H3C_ContinuityProtection.execute(
                m_unwired, latent, seg_124,
            ).args
            self.assertIsNotNone(m_unwired.model_options.get('context_handler'))
            self.assertNotIn('context_handler', prot_model2.model_options)
            self.assertIn('Stripped unused Context Windows handler', prot_info2)
            run(prot_model2, prepared2, steps=4)
        self.assertTrue(owned2.protection_receipt.complete)

    def test_preserves_frozen_ending_in_both_outputs(self):
        _,model,prepared,segment,original,receipt=self.setup_run(capstone=False,ending=True)
        with mock.patch.object(protection,'_current_source'):
            outputs,_=run(model,prepared)
        for output in outputs:
            self.assertTrue(torch.equal(output['samples'].tensors[0][:,:,-7:],segment.ending_video))

    def test_cut_memory_samples_without_noise_mask_and_records_descriptor(self):
        from h3_continuity import nodes, timing
        tokens = timing.tokens_for_frames(90)
        video = torch.randn(1, 24, tokens, 4, 4) * 1.5 - 1.2
        audio = torch.randn(1, 32, 2, timing.ticks_for_frames(90))
        latent = dict(samples=NestedTensor((video, audio)))
        plan = nodes.SegmentPlan(None, 0, 0, 90, (4, 4), None, None,
                                 protection_source=dict(status='ready', mode='cut_memory', context_noise=False))
        prepared, originals = protection.prepare_latent(latent, plan)
        anchor = torch.randn(1, 24, 15, 4, 4) * 0.4 + 0.5
        base = patcher()
        with mock.patch.object(protection, '_current_source'):
            model, receipt = protection.patch_model(
                base, prepared, plan, originals, None, dict(method=protection.METHOD, mode='cut_memory', source_stamp=[1,2]),
                anchor_video=anchor, anchor_offset=0, strength=0.70, mode='full')
            outputs, guider = run(model, prepared, steps=4)
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.descriptor['strength'], 0.70)
        self.assertEqual(receipt.descriptor['protection_mode'], 'full')
        self.assertTrue(all(mask is None for _, _, mask, _ in guider.calls))
        for output in outputs:
            self.assertIn(disk_cache.content_digest(output['samples']), receipt.accepted)
        guider = CpuGuider(model)
        bad_mask = NestedTensor([torch.ones_like(t) for t in prepared['samples'].tensors])
        with mock.patch.object(protection, '_current_source'):
            with self.assertRaisesRegex(ValueError, 'noise mask'):
                guider.sample(NestedTensor([torch.zeros_like(t) for t in prepared['samples'].tensors]),
                              prepared['samples'], object(), torch.linspace(1, 0, 5), denoise_mask=bad_mask)

    def test_windows_added_after_preparation_and_double_protection_fail(self):
        _,model,prepared,segment,original,receipt=self.setup_run()
        with self.assertRaisesRegex(ValueError,'already protected'):
            protection.patch_model(model,prepared,segment,original,None,{})
        model.model_options['context_handler']=object()
        guider=CpuGuider(model)
        with mock.patch.object(protection,'_current_source'):
            with self.assertRaisesRegex(ValueError,'Context Windows'):
                run(model,prepared)

    def test_invalid_schedules_reject_before_model_call_and_receipt_stays_empty(self):
        for sigmas in (torch.tensor([1.,0.5,.5,0]),torch.tensor([1.,.2]),torch.tensor([1.,float('nan'),0])):
            _,model,prepared,segment,original,receipt=self.setup_run()
            guider=CpuGuider(model)
            with mock.patch.object(protection,'_current_source'):
                with self.assertRaises(ValueError):
                    guider.sample(NestedTensor([torch.zeros_like(t) for t in prepared['samples'].tensors]),prepared['samples'],object(),sigmas,
                                  denoise_mask=prepared['noise_mask'])
            self.assertFalse(guider.calls)
            self.assertFalse(receipt.complete)

    def test_empty_schedule_is_not_an_executed_receipt(self):
        _,model,prepared,segment,original,receipt=self.setup_run()
        guider=CpuGuider(model)
        result=guider.sample(prepared['samples'],prepared['samples'],object(),torch.tensor([]))
        self.assertIs(result,prepared['samples'])
        self.assertFalse(receipt.complete)

    def test_changed_sampling_input_or_mask_fails_before_model_evaluation(self):
        for change in ('samples','noise_mask'):
            _,model,prepared,segment,original,receipt=self.setup_run()
            guider=CpuGuider(model)
            samples=prepared['samples']+1 if change=='samples' else prepared['samples']
            mask=NestedTensor([torch.zeros_like(t) for t in prepared['noise_mask'].tensors]) if change=='noise_mask' else prepared['noise_mask']
            with mock.patch.object(protection,'_current_source'):
                with self.assertRaisesRegex(ValueError,'prepared.*input|prepared.*mask'):
                    guider.sample(NestedTensor([torch.zeros_like(t) for t in samples.tensors]),samples,
                                  object(),torch.linspace(1,0,9),denoise_mask=mask)
            self.assertFalse(guider.calls)
            self.assertFalse(receipt.complete)

    def test_mixed_av_dtype_binding_matches_native_packing(self):
        latent,segment,front=carried(dtype=torch.bfloat16)
        latent['samples']=NestedTensor((latent['samples'].tensors[0],latent['samples'].tensors[1].float()))
        prepared,original=protection.prepare_latent(latent,segment,front)
        with mock.patch.object(protection,'_current_source'):
            model,receipt=protection.patch_model(patcher(),prepared,segment,original,front,dict(source_stamp=[1,2]))
            outputs,_=run(model,prepared)
        self.assertTrue(receipt.complete)
        for output in outputs:
            self.assertTrue(torch.equal(output['samples'].tensors[0][:,:,:12],original.float()))

    def test_device_stats_caches_clear_after_normal_and_failed_runs_and_repopulate_on_reroll(self):
        _, model, prepared, segment, original, receipt = self.setup_run()
        seen_caches = []
        misses = []
        real_stats_on_device = protection._stats_on_device

        def spy_stats_on_device(stats, device, cache):
            if not any(c is cache for c in seen_caches):
                seen_caches.append(cache)
            if str(device) not in cache:
                misses.append(id(cache))
            return real_stats_on_device(stats, device, cache)

        with (mock.patch.object(protection, '_current_source'),
              mock.patch.object(protection, '_stats_on_device', side_effect=spy_stats_on_device)):
            populated_in_run1 = []
            run(model, prepared, steps=4,
                callback=lambda *a: populated_in_run1.append(len(seen_caches) == 2 and all(len(c) == 1 for c in seen_caches)))
            self.assertEqual(len(seen_caches), 2)
            self.assertEqual(len(misses), 2)
            self.assertTrue(populated_in_run1 and all(populated_in_run1))
            self.assertTrue(all(len(c) == 0 for c in seen_caches))

            # Pre-populate stale entries to confirm sample() clears both caches on entry as well as on failure.
            for c in seen_caches:
                c['stale'] = object()
            misses.clear()
            stale_during_predict = []

            def check_cleared(xx, tt, **c):
                stale_during_predict.append(any('stale' in cache for cache in seen_caches))
                return xx.clone()

            with self.assertRaisesRegex(RuntimeError, 'sampler failed'):
                run(model, prepared, steps=4, fail=True, custom_predict=check_cleared)
            self.assertTrue(stale_during_predict)
            self.assertFalse(any(stale_during_predict))
            self.assertEqual(len(misses), 2)
            self.assertTrue(all(len(c) == 0 for c in seen_caches))

            # A subsequent reroll repopulates both caches from CPU stats and clears them again on exit.
            misses.clear()
            populated_in_reroll = []
            run(model, prepared, steps=4,
                callback=lambda *a: populated_in_reroll.append(all(len(c) == 1 for c in seen_caches)))
            self.assertEqual(len(misses), 2)
            self.assertTrue(populated_in_reroll and all(populated_in_reroll))
            self.assertTrue(all(len(c) == 0 for c in seen_caches))
            self.assertTrue(receipt.complete)

    def test_callback_defers_sample_digest_until_after_sampling(self):
        _, model, prepared, segment, original, receipt = self.setup_run()
        with (mock.patch.object(protection, '_current_source'),
              mock.patch.object(protection, '_sample_digest', wraps=protection._sample_digest) as digest_spy):
            calls_during_steps = []
            (normal, denoised), _ = run(
                model, prepared, steps=8,
                callback=lambda *a: calls_during_steps.append(digest_spy.call_count))
            # Only the initial latent_image validation runs before the step loop; callbacks never hash per step.
            self.assertEqual(calls_during_steps, [1] * 8)
            # 1 for latent_image input validation + 1 for final result + 1 for final last_restored.
            self.assertEqual(digest_spy.call_count, 3)
            self.assertIn(disk_cache.content_digest(normal['samples']), receipt.accepted)
            self.assertIn(disk_cache.content_digest(denoised['samples']), receipt.accepted)

            digest_spy.reset_mock()

            def fail_on_step_1(step, x0, x, total):
                if step == 1:
                    raise RuntimeError('preview failed')

            with self.assertRaisesRegex(RuntimeError, 'preview failed'):
                run(model, prepared, steps=4, callback=fail_on_step_1)
            self.assertEqual(digest_spy.call_count, 1)
            self.assertFalse(receipt.accepted)

    def test_tail_noise_aug_preserves_scoped_seam_lora_in_both_wrapper_orders_and_windows(self):
        import tempfile
        from pathlib import Path
        from safetensors.torch import save_file
        from h3_continuity import learned_continuity as lc

        hidden_dim = 16

        class _MockAttn(torch.nn.Module):
            def __init__(self, dim):
                super().__init__()
                self.qkv_proj = torch.nn.Linear(dim, dim, bias=False)
                self.out_proj = torch.nn.Linear(dim, dim, bias=False)

        class _MockBlock(torch.nn.Module):
            def __init__(self, dim):
                super().__init__()
                self.attn = _MockAttn(dim)

        class _MockDM(torch.nn.Module):
            def __init__(self, num_blocks, dim):
                super().__init__()
                self.patch_size = (1, 2, 2)
                self.blocks = torch.nn.ModuleList([_MockBlock(dim) for _ in range(num_blocks)])
                self.seen = []

            def forward(self, x, timestep, context, transformer_options=None,
                        minimax_payload=None, denoise_mask=None, audio_denoise_mask=None, **kwargs):
                v_in = x[0]
                t_tok = int(v_in.shape[2])
                frame_rows = 4
                va = 2
                vb = va + t_tok * frame_rows
                seq_len = vb
                if transformer_options is not None and 'minimax_h3_layout' not in transformer_options:
                    transformer_options['minimax_h3_layout'] = types.SimpleNamespace(
                        segments=((0, va, 'text'), (va, vb, 'video')),
                        signature=(1, t_tok, 2, 2),
                        seq_len=seq_len,
                    )
                self.seen.append((
                    v_in.clone(),
                    denoise_mask.clone() if denoise_mask is not None else None,
                    dict(transformer_options) if isinstance(transformer_options, dict) else transformer_options,
                ))
                # Deterministically project video latent into [seq_len, hidden_dim] so LoRA hooks run on real tensors.
                h = torch.zeros(seq_len, hidden_dim, dtype=torch.float32)
                h[va:vb] = v_in[0, :hidden_dim, :, :2, :2].permute(1, 2, 3, 0).reshape(t_tok * frame_rows, hidden_dim)
                for b_idx in lc.SEAM_LORA_BLOCKS:
                    blk = self.blocks[b_idx]
                    h = h + blk.attn.out_proj(blk.attn.qkv_proj(h))
                return h

        def _make_patcher_with_dm(seed=701):
            torch.manual_seed(seed)
            dm = _MockDM(max(lc.SEAM_LORA_BLOCKS) + 1, hidden_dim)
            for p in dm.parameters():
                torch.nn.init.normal_(p, mean=0.0, std=0.05)
            dm.requires_grad_(False)
            dm.eval()
            base = patcher()
            base.model.diffusion_model = dm
            return base, dm

        def _invoke_dm_wrappers(patched_model, v_in, a_in, sigma_v, dmask, t_opts):
            dm_wrappers = pe.get_all_wrappers(
                pe.WrappersMP.DIFFUSION_MODEL, patched_model.model_options, is_model_options=True
            )
            dm_exec = pe.WrapperExecutor.new_executor(
                lambda x_pair, ts, ctx, to, **kw: patched_model.model.diffusion_model(
                    x_pair, ts, ctx, transformer_options=to, **kw
                ),
                dm_wrappers,
            )
            return dm_exec.execute(
                [v_in.clone(), a_in.clone()],
                torch.tensor([sigma_v * 1000.0]),
                None,
                t_opts,
                denoise_mask=dmask,
            )

        with tempfile.TemporaryDirectory() as tmp:
            torch.manual_seed(702)
            lora_path = Path(tmp) / 'tiny_seam_lora.safetensors'
            lora_sd = {}
            for b_idx in lc.SEAM_LORA_BLOCKS:
                for proj in ('qkv_proj', 'out_proj'):
                    prefix = f'diffusion_model.blocks.{b_idx}.attn.{proj}'
                    lora_sd[f'{prefix}.lora_down.weight'] = torch.randn(lc.SEAM_LORA_RANK, hidden_dim) * 0.25
                    lora_sd[f'{prefix}.lora_up.weight'] = torch.randn(hidden_dim, lc.SEAM_LORA_RANK) * 0.25
                    lora_sd[f'{prefix}.alpha'] = torch.tensor(float(lc.SEAM_LORA_RANK))
            save_file(lora_sd, str(lora_path))

            # Unwindowed continuation: prefix_steps = 12, tail_noise_aug = 0.10, low sigma_v = 0.25
            # -> tail_noise_aug_schedule(12, 0.10)[0] == 0.18 -> eff_mask[:, :, 0] == 0.72 >= 0.5.
            torch.manual_seed(703)
            latent, segment, front = carried()
            prepared, originals = protection.prepare_latent(latent, segment, front)
            descriptor = dict(method=protection.METHOD, source_stamp=[1, 2])
            v_in, a_in = prepared['samples'].tensors
            t_tok = int(v_in.shape[2])
            dmask = torch.ones(1, 1, t_tok, int(v_in.shape[3]), int(v_in.shape[4]))
            dmask[:, :, :int(originals.shape[2])] = 0.0
            low_sigma = 0.25

            # Baseline: protection only (no LoRA) to verify non-zero LoRA contribution on the same v_mod/eff_mask.
            base_ref, dm_ref = _make_patcher_with_dm(seed=701)
            with mock.patch.object(protection, '_current_source'):
                prot_only, receipt_only = protection.patch_model(
                    base_ref, prepared, segment, originals, front, descriptor, tail_noise_aug=0.10
                )
            receipt_only.schedule = [1.0, low_sigma, 0.0]
            with torch.no_grad():
                caller_opts_ref = {'sample_sigmas': torch.tensor([1.0, low_sigma, 0.0])}
                out_no_lora = _invoke_dm_wrappers(prot_only, v_in, a_in, low_sigma, dmask, caller_opts_ref)
            self.assertEqual(receipt_only.tail_noise_calls, 1)
            seen_v_ref, seen_m_ref, _ = dm_ref.seen[-1]
            self.assertGreaterEqual(float(seen_m_ref[:, :, 0].min().item()), 0.5)
            self.assertFalse(torch.equal(seen_v_ref, v_in))
            self.assertNotIn(protection.PRE_AUG_DENOISE_MASK_KEY, caller_opts_ref)

            # Order 1: H3C_ContinuityProtection BEFORE apply_seam_continuity_lora(..., seam_scoped=True).
            base_1, dm_1 = _make_patcher_with_dm(seed=701)
            with mock.patch.object(protection, '_current_source'):
                prot_first, receipt_1 = protection.patch_model(
                    base_1, prepared, segment, originals, front, descriptor, tail_noise_aug=0.10
                )
            prot_then_lora = lc.apply_seam_continuity_lora(
                prot_first, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            receipt_1.schedule = [1.0, low_sigma, 0.0]
            caller_opts_1 = {'sample_sigmas': torch.tensor([1.0, low_sigma, 0.0])}
            with torch.no_grad():
                out_prot_first = _invoke_dm_wrappers(prot_then_lora, v_in, a_in, low_sigma, dmask, caller_opts_1)
            self.assertEqual(receipt_1.tail_noise_calls, 1)
            seen_v_1, seen_m_1, _ = dm_1.seen[-1]
            self.assertTrue(torch.equal(seen_v_1, seen_v_ref))
            self.assertTrue(torch.equal(seen_m_1, seen_m_ref))
            self.assertNotIn(protection.PRE_AUG_DENOISE_MASK_KEY, caller_opts_1)
            self.assertNotIn('minimax_h3_layout', caller_opts_1)
            self.assertGreater(float((out_prot_first - out_no_lora).abs().max().item()), 1e-4)

            # Order 2 (reversed): apply_seam_continuity_lora(..., seam_scoped=True) BEFORE H3C_ContinuityProtection.
            base_2, dm_2 = _make_patcher_with_dm(seed=701)
            lora_first = lc.apply_seam_continuity_lora(
                base_2, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            with mock.patch.object(protection, '_current_source'):
                lora_then_prot, receipt_2 = protection.patch_model(
                    lora_first, prepared, segment, originals, front, descriptor, tail_noise_aug=0.10
                )
            receipt_2.schedule = [1.0, low_sigma, 0.0]
            caller_opts_2 = {'sample_sigmas': torch.tensor([1.0, low_sigma, 0.0])}
            with torch.no_grad():
                out_lora_first = _invoke_dm_wrappers(lora_then_prot, v_in, a_in, low_sigma, dmask, caller_opts_2)
            self.assertEqual(receipt_2.tail_noise_calls, 1)
            seen_v_2, seen_m_2, _ = dm_2.seen[-1]
            self.assertTrue(torch.equal(seen_v_2, seen_v_ref))
            self.assertTrue(torch.equal(seen_m_2, seen_m_ref))
            self.assertNotIn(protection.PRE_AUG_DENOISE_MASK_KEY, caller_opts_2)
            self.assertNotIn('minimax_h3_layout', caller_opts_2)
            self.assertTrue(torch.allclose(out_prot_first, out_lora_first, atol=1e-6))

            # Windowed sampling: context_window present in transformer_options.
            torch.manual_seed(704)
            long_lat, long_seg, long_front = self._carried_long(total_frames=413, context=39)
            long_prep, long_orig = protection.prepare_latent(long_lat, long_seg, long_front)
            full_v, full_a = long_prep['samples'].tensors
            full_dmask = torch.ones(1, 1, int(full_v.shape[2]), int(full_v.shape[3]), int(full_v.shape[4]))
            full_dmask[:, :, :int(long_orig.shape[2])] = 0.0  # 12 prefix tokens

            base_w_ref, _ = _make_patcher_with_dm(seed=701)
            base_w_ref.model_options['context_handler'] = object()
            with mock.patch.object(protection, '_current_source'):
                prot_w_only, rec_w_only = protection.patch_model(
                    base_w_ref, long_prep, long_seg, long_orig, long_front, descriptor,
                    tail_noise_aug=0.10, windowed=True,
                )
            rec_w_only.schedule = [1.0, 0.25, 0.04, 0.0]

            base_w, dm_w = _make_patcher_with_dm(seed=701)
            base_w.model_options['context_handler'] = object()
            with mock.patch.object(protection, '_current_source'):
                prot_w, rec_w = protection.patch_model(
                    base_w, long_prep, long_seg, long_orig, long_front, descriptor,
                    tail_noise_aug=0.10, windowed=True,
                )
            prot_w_lora = lc.apply_seam_continuity_lora(
                prot_w, strength=1.0, path=lora_path, seam_scoped=True, seam_window_tokens=4
            )
            rec_w.schedule = [1.0, 0.25, 0.04, 0.0]

            # Window 0 [0..19]: 12 local prefix tokens; sigma=0.25 raises eff_mask[:,:,0] >= 0.5.
            w0 = types.SimpleNamespace(index_list=list(range(0, 20)))
            w0_opts = {'context_window': w0}
            with torch.no_grad():
                out_w0_base = _invoke_dm_wrappers(
                    prot_w_only, full_v[:, :, w0.index_list], full_a, 0.25, full_dmask[:, :, w0.index_list],
                    {'context_window': w0},
                )
                out_w0_lora = _invoke_dm_wrappers(
                    prot_w_lora, full_v[:, :, w0.index_list], full_a, 0.25, full_dmask[:, :, w0.index_list],
                    w0_opts,
                )
            self.assertNotIn(protection.PRE_AUG_DENOISE_MASK_KEY, w0_opts)
            self.assertGreaterEqual(float(dm_w.seen[-1][1][:, :, 0].min().item()), 0.5)
            self.assertGreater(float((out_w0_lora - out_w0_base).abs().max().item()), 1e-4)

            # Overlapping window [10..29]: 2 local prefix tokens (global 10, 11); sigma=0.04 raises eff_mask[:,:,0] >= 0.5.
            w_ov = types.SimpleNamespace(index_list=list(range(10, 30)))
            w_ov_opts = {'context_window': w_ov}
            with torch.no_grad():
                out_wov_base = _invoke_dm_wrappers(
                    prot_w_only, full_v[:, :, w_ov.index_list], full_a, 0.04, full_dmask[:, :, w_ov.index_list],
                    {'context_window': w_ov},
                )
                out_wov_lora = _invoke_dm_wrappers(
                    prot_w_lora, full_v[:, :, w_ov.index_list], full_a, 0.04, full_dmask[:, :, w_ov.index_list],
                    w_ov_opts,
                )
            self.assertNotIn(protection.PRE_AUG_DENOISE_MASK_KEY, w_ov_opts)
            self.assertGreaterEqual(float(dm_w.seen[-1][1][:, :, 0].min().item()), 0.5)
            self.assertGreater(float((out_wov_lora - out_wov_base).abs().max().item()), 1e-4)

            # Later window [20..39]: 0 prefix tokens (all-ones mask) -> strict no-op, no key leakage.
            w_late = types.SimpleNamespace(index_list=list(range(20, 40)))
            w_late_opts = {'context_window': w_late}
            with torch.no_grad():
                out_wlate_base = _invoke_dm_wrappers(
                    prot_w_only, full_v[:, :, w_late.index_list], full_a, 0.04, full_dmask[:, :, w_late.index_list],
                    {'context_window': w_late},
                )
                out_wlate_lora = _invoke_dm_wrappers(
                    prot_w_lora, full_v[:, :, w_late.index_list], full_a, 0.04, full_dmask[:, :, w_late.index_list],
                    w_late_opts,
                )
            self.assertNotIn(protection.PRE_AUG_DENOISE_MASK_KEY, w_late_opts)
            self.assertTrue(torch.equal(out_wlate_lora, out_wlate_base))


if __name__=='__main__':unittest.main()
