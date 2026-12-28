import os
import tempfile
import unittest

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
import comfy.nested_tensor
from h3_continuity import audio_halo, nodes, store, timing
from tests.python.test_audio_halo_decode import _FiniteRFConvAudioVAE
from tests.python.test_continuous_latent_export import _MockNonCausalVAE, _MockTemporalVAE


class _CountingTemporalVAE(_MockTemporalVAE):
    """Records token counts passed into `_adaptive_decode` so tests prove dead carried chunks are skipped."""

    def __init__(self):
        super().__init__()
        self.chunk_calls = 0
        orig = self.first_stage_model._adaptive_decode

        def tracked(clip_z, frame_slice=None):
            self.chunk_calls += 1
            return orig(clip_z, frame_slice=frame_slice)

        self.first_stage_model._adaptive_decode = tracked


class ContextAVDecodeTest(unittest.TestCase):
    def test_full_clip_audio_halo_lookback_matches_continuous_and_raw_gain(self):
        from h3_continuity import continuous_decode

        gen = torch.Generator().manual_seed(111)
        prev_v = torch.randn((1, 24, timing.tokens_for_frames(124), 3, 4), generator=gen)
        prev_a = torch.randn((1, 32, 2, timing.ticks_for_frames(124)), generator=gen) * 0.6
        cur_v = torch.randn((1, 24, timing.tokens_for_frames(124), 3, 4), generator=gen)
        cur_a = torch.randn((1, 32, 2, timing.ticks_for_frames(124)), generator=gen) * 0.6
        ctx_tokens = timing.tokens_for_frames(39)
        ctx_ticks = timing.ticks_for_frames(39)
        cur_v[:, :, :ctx_tokens] = prev_v[:, :, -ctx_tokens:]
        cur_a[..., :ctx_ticks] = prev_a[..., -ctx_ticks:]

        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 124}, prev_v, prev_a)
        seg = nodes.SegmentPlan(seq, 39, ctx_ticks, 124, (3, 4), cur_v[:, :, :ctx_tokens], cur_a[..., :ctx_ticks])
        samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}

        vae = _MockTemporalVAE()
        audio_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)

        # Reference: continuous stitched audio decode
        tail_start = timing.audio_tail_start(124, prev_a.shape[-1], 39)
        stitched_a = torch.cat([prev_a[..., :tail_start], cur_a], dim=-1)
        ref_full, _ = audio_halo.decode_audio_halo(audio_vae, stitched_a, core_ticks=256, halo_ticks=40, normalize="raw")
        ref_cur = ref_full[:, tail_start * 800 :]

        images, audio, info = continuous_decode.decode_context_av(
            samples, vae, audio_vae=audio_vae, segment=seg, audio_normalize="raw", halo_ticks=40, video_output="full_clip"
        )
        self.assertEqual(tuple(images.shape), (124, 48, 64, 3))
        self.assertEqual(audio["sample_rate"], 32000)
        self.assertEqual(tuple(audio["waveform"].shape), (1, 2, cur_a.shape[-1] * 800))
        self.assertLess(float((audio["waveform"][0] - ref_cur).abs().max()), 1e-5)
        self.assertIn("full_clip", info)

        # std5 normalization scales by max(1.0, std * 5.0)
        _, audio_std5, _ = continuous_decode.decode_context_av(
            samples, vae, audio_vae=audio_vae, segment=seg, audio_normalize="std5", halo_ticks=40, video_output="full_clip"
        )
        expected_std5 = audio_halo.apply_std5_normalization(ref_cur)
        self.assertLess(float((audio_std5["waveform"][0] - expected_std5).abs().max()), 1e-5)

    def test_full_clip_drop_in_compatible_with_save_segment(self):
        from h3_continuity import continuous_decode

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "dropin")
            os.makedirs(folder, exist_ok=True)
            gen = torch.Generator().manual_seed(222)
            prev_v = torch.randn((1, 24, timing.tokens_for_frames(73), 3, 4), generator=gen)
            prev_a = torch.randn((1, 32, 2, timing.ticks_for_frames(73)), generator=gen) * 0.4
            prev_entry = {
                "index": 1, "stem": "seg_0001", "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": 64, "latent_height": 48, "audio_sample_rate": 32000, "created": "2026-12-21T10:00:01",
            }
            store.save_segment(folder, prev_entry, prev_v, prev_a, torch.zeros((2, timing.sample_at_frame(73, 32000))))
            store.write_manifest(folder, {"segments": [prev_entry]})

            cur_v = torch.randn((1, 24, timing.tokens_for_frames(73), 3, 4), generator=gen)
            cur_a = torch.randn((1, 32, 2, timing.ticks_for_frames(73)), generator=gen) * 0.4
            ctx_tokens = timing.tokens_for_frames(22)
            ctx_ticks = timing.ticks_for_frames(22)
            cur_v[:, :, :ctx_tokens] = prev_v[:, :, -ctx_tokens:]
            cur_a[..., :ctx_ticks] = prev_a[..., -ctx_ticks:]

            seq = nodes.SequenceRef("dropin", folder, 2, prev_entry, prev_v, prev_a)
            seg = nodes.SegmentPlan(seq, 22, ctx_ticks, 73, (3, 4), cur_v[:, :, :ctx_tokens], cur_a[..., :ctx_ticks])
            samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}

            vae = _MockTemporalVAE()
            audio_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
            images, audio, _ = continuous_decode.decode_context_av(
                samples, vae, audio_vae=audio_vae, segment=seg, video_output="full_clip"
            )

            # Wire directly into H3C_SaveSegment.execute (including guide_frames=images!)
            nodes.H3C_SaveSegment.execute(
                seg, samples, fps=24.0, write_full_video=False, crf=18,
                images=images, audio=audio, guide_frames=images,
            )
            manifest = store.load_manifest(folder)
            self.assertEqual(len(manifest["segments"]), 2)
            saved2 = manifest["segments"][1]
            self.assertEqual(saved2["video"]["frames"], 73 - 22)
            self.assertTrue(store.has_overlap_video(folder, saved2))
            self.assertTrue(os.path.isfile(store.memory_frames_path(folder, saved2)))
            self.assertTrue(os.path.isfile(os.path.join(folder, saved2["stem"] + "_guide.png")))

    def test_new_frames_only_skips_dead_carried_video_chunks_and_matches_full_decode(self):
        from h3_continuity import continuous_decode

        gen = torch.Generator().manual_seed(333)
        for total_frames, ctx_frames, expected_skipped in ((124, 39, 1), (175, 90, 4), (226, 141, 7)):
            with self.subTest(total_frames=total_frames, ctx_frames=ctx_frames):
                v = torch.randn((1, 24, timing.tokens_for_frames(total_frames), 3, 4), generator=gen)
                a = torch.randn((1, 32, 2, timing.ticks_for_frames(total_frames)), generator=gen) * 0.4
                seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": total_frames}, v, a)
                seg = nodes.SegmentPlan(seq, ctx_frames, timing.ticks_for_frames(ctx_frames), total_frames, (3, 4), None, None)
                samples = {"samples": comfy.nested_tensor.NestedTensor((v, a))}

                full_vae = _CountingTemporalVAE()
                full_imgs, _, _ = continuous_decode.decode_context_av(
                    samples, full_vae, audio_vae=None, segment=seg, video_output="full_clip"
                )

                fast_vae = _CountingTemporalVAE()
                new_imgs, _, info = continuous_decode.decode_context_av(
                    samples, fast_vae, audio_vae=None, segment=seg, video_output="new_frames_only"
                )
                self.assertEqual(new_imgs.shape[0], total_frames - ctx_frames)
                self.assertEqual(full_vae.chunk_calls - fast_vae.chunk_calls, expected_skipped)
                self.assertLess(float((new_imgs - full_imgs[ctx_frames:]).abs().max()), 1e-6)
                self.assertIn("skipped", info.lower())

    def test_new_frames_only_context_22_and_5_floor_aligned_audio_no_negative_slice(self):
        from h3_continuity import continuous_decode

        gen = torch.Generator().manual_seed(444)
        audio_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
        vae = _MockTemporalVAE()

        for ctx_frames in (22, 5):
            with self.subTest(ctx_frames=ctx_frames):
                prev_v = torch.randn((1, 24, timing.tokens_for_frames(73), 3, 4), generator=gen)
                prev_a = torch.randn((1, 32, 2, timing.ticks_for_frames(73)), generator=gen) * 0.5
                cur_v = torch.randn((1, 24, timing.tokens_for_frames(73), 3, 4), generator=gen)
                cur_a = torch.randn((1, 32, 2, timing.ticks_for_frames(73)), generator=gen) * 0.5
                ctx_tok = timing.tokens_for_frames(ctx_frames)
                ctx_ticks = timing.ticks_for_frames(ctx_frames)
                tail_start = timing.audio_tail_start(73, prev_a.shape[-1], ctx_frames)
                cur_v[:, :, :ctx_tok] = prev_v[:, :, -ctx_tok:]
                cur_a[..., :ctx_ticks] = prev_a[..., tail_start : tail_start + ctx_ticks]

                seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 73}, prev_v, prev_a)
                seg = nodes.SegmentPlan(seq, ctx_frames, ctx_ticks, 73, (3, 4), cur_v[:, :, :ctx_tok], cur_a[..., :ctx_ticks])
                samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}

                new_imgs, new_audio, _ = continuous_decode.decode_context_av(
                    samples, vae, audio_vae=audio_vae, segment=seg, halo_ticks=40, video_output="new_frames_only"
                )
                self.assertEqual(new_imgs.shape[0], 73 - ctx_frames)
                start_s = timing.sample_at_frame(ctx_frames, 32000)
                want_s = timing.sample_at_frame(73, 32000) - start_s
                self.assertEqual(new_audio["waveform"].shape[-1], want_s)

                # Continuous audio reference: prev_a[..., :tail_start] + cur_a -> slice [tail_start*800 + start_s : +want_s]
                stitched_a = torch.cat([prev_a[..., :tail_start], cur_a], dim=-1)
                ref_full, _ = audio_halo.decode_audio_halo(audio_vae, stitched_a, core_ticks=256, halo_ticks=40, normalize="raw")
                ref_slice = ref_full[:, tail_start * 800 + start_s : tail_start * 800 + start_s + want_s]
                self.assertLess(float((new_audio["waveform"][0] - ref_slice).abs().max()), 1e-5)

                # For ctx_frames=5, video should match stitched [prev_v[:-2], cur_v] at new frames!
                if ctx_frames == 5:
                    stitched_v = torch.cat([prev_v[:, :, :-2], cur_v], dim=2)
                    ref_v = vae.first_stage_model.decode_temporal(stitched_v)[0].permute(1, 2, 3, 0)
                    self.assertLess(float((new_imgs - ref_v[73:]).abs().max()), 1e-6)

    def test_noncausal_new_frames_only_and_optional_inputs(self):
        from h3_continuity import continuous_decode

        gen = torch.Generator().manual_seed(555)
        v = torch.randn((1, 24, timing.tokens_for_frames(73), 3, 4), generator=gen)
        a = torch.randn((1, 32, 2, timing.ticks_for_frames(73)), generator=gen)
        samples = {"samples": comfy.nested_tensor.NestedTensor((v, a))}

        # Noncausal Sol-H3-VAE in new_frames_only crops cleanly to images[context_frames:]
        nc_vae = _MockNonCausalVAE()
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 73}, v, a)
        seg = nodes.SegmentPlan(seq, 22, timing.ticks_for_frames(22), 73, (3, 4), None, None)
        imgs, audio, info = continuous_decode.decode_context_av(
            samples, nc_vae, audio_vae=None, segment=seg, video_output="new_frames_only"
        )
        self.assertEqual(imgs.shape[0], 73 - 22)
        self.assertIsNone(audio)
        self.assertIn("noncausal", info.lower())

        # segment=None and audio_vae=None work cleanly
        imgs_fresh, audio_fresh, _ = continuous_decode.decode_context_av(
            samples, _MockTemporalVAE(), audio_vae=None, segment=None
        )
        self.assertEqual(imgs_fresh.shape[0], 73)
        self.assertIsNone(audio_fresh)

    def test_prev_audio_halo_skipped_when_audio_not_carried_or_offset(self):
        from h3_continuity import continuous_decode

        audio_vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
        vae = _MockTemporalVAE()
        prev_v = torch.zeros((1, 24, timing.tokens_for_frames(73), 3, 4))
        prev_a = torch.ones((1, 32, 2, timing.ticks_for_frames(73)))  # loud unrelated audio
        cur_v = torch.zeros((1, 24, timing.tokens_for_frames(73), 3, 4))
        cur_a = torch.zeros((1, 32, 2, timing.ticks_for_frames(73)))  # silent Clip 2
        samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 73}, prev_v, prev_a)

        # Case 1: carry_audio=False or pin_target_audio=True -> carried_ticks == 0 -> NO prev_audio bleed!
        seg_no_audio = nodes.SegmentPlan(seq, 5, 0, 73, (3, 4), cur_v[:, :, :2], None)
        _, aud_full, info_full = continuous_decode.decode_context_av(
            samples, vae, audio_vae=audio_vae, segment=seg_no_audio, halo_ticks=40, video_output="full_clip"
        )
        self.assertIn("prev_lookback=0", info_full)
        self.assertLess(float(aud_full["waveform"].abs().max()), 1e-5)

        _, aud_new, info_new = continuous_decode.decode_context_av(
            samples, vae, audio_vae=audio_vae, segment=seg_no_audio, halo_ticks=40, video_output="new_frames_only"
        )
        self.assertLess(float(aud_new["waveform"].abs().max()), 1e-5)

        # Case 2: audio_context_frames < context_frames -> carried_audio_start > 0 -> NO prev_audio prepend at tick 0!
        seg_offset = nodes.SegmentPlan(seq, 39, timing.ticks_for_frames(22), 73, (3, 4), cur_v[:, :, :12], cur_a[..., :37])
        seg_offset.carried_audio_start = timing.ticks_for_frames(39) - timing.ticks_for_frames(22)
        _, aud_off, info_off = continuous_decode.decode_context_av(
            samples, vae, audio_vae=audio_vae, segment=seg_offset, halo_ticks=40, video_output="full_clip"
        )
        self.assertIn("prev_lookback=0", info_off)
        self.assertLess(float(aud_off["waveform"].abs().max()), 1e-5)

    def test_vae_calibrator_calibrates_carried_prefix_and_matches_new_frames_only(self):
        from h3_continuity import continuous_decode, learned_continuity

        gen = torch.Generator().manual_seed(606)
        total_frames = 124
        ctx_frames = 39
        ctx_tokens = timing.tokens_for_frames(ctx_frames)
        prev_v = torch.randn((1, 24, timing.tokens_for_frames(total_frames), 3, 4), generator=gen)
        prev_a = torch.randn((1, 32, 2, timing.ticks_for_frames(total_frames)), generator=gen) * 0.4
        cur_v = torch.randn((1, 24, timing.tokens_for_frames(total_frames), 3, 4), generator=gen)
        cur_a = torch.randn((1, 32, 2, timing.ticks_for_frames(total_frames)), generator=gen) * 0.4
        cur_v[:, :, :ctx_tokens] = prev_v[:, :, -ctx_tokens:]

        prev_v_orig = prev_v.clone()
        cur_v_orig = cur_v.clone()

        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": total_frames}, prev_v, prev_a)
        seg = nodes.SegmentPlan(seq, ctx_frames, timing.ticks_for_frames(ctx_frames), total_frames, (3, 4), None, None)
        samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}

        vae = _MockTemporalVAE()
        raw_full, _, _ = continuous_decode.decode_context_av(
            samples, vae, audio_vae=None, segment=seg, video_output="full_clip", vae_calibrator_strength=0.0
        )
        cal_full, _, _ = continuous_decode.decode_context_av(
            samples, vae, audio_vae=None, segment=seg, video_output="full_clip", vae_calibrator_strength=1.0
        )
        cal_new, _, _ = continuous_decode.decode_context_av(
            samples, vae, audio_vae=None, segment=seg, video_output="new_frames_only", vae_calibrator_strength=1.0
        )

        # Reference: calibrate entire video tensor with preserve_prefix_tokens=0
        _, calibrator = learned_continuity.load_vae_roundtrip_calibrator()
        with torch.no_grad():
            expected_z = calibrator(cur_v, strength=1.0, preserve_prefix_tokens=0)
        expected_full = vae.first_stage_model.decode_temporal(expected_z)[0].permute(1, 2, 3, 0)[:total_frames]

        # Carried prefix frames [:ctx_frames] must be calibrated (not left raw)
        self.assertGreater(float((cal_full[:ctx_frames] - raw_full[:ctx_frames]).abs().max()), 1e-4)
        self.assertLess(float((cal_full - expected_full).abs().max()), 1e-6)
        # new_frames_only must match full_clip[ctx_frames:] exactly (same SE global pooling)
        self.assertEqual(cal_new.shape[0], total_frames - ctx_frames)
        self.assertLess(float((cal_new - cal_full[ctx_frames:]).abs().max()), 1e-6)
        # Input tensors remain unmutated
        self.assertTrue(torch.equal(cur_v, cur_v_orig))
        self.assertTrue(torch.equal(prev_v, prev_v_orig))

    def test_vae_calibrator_5token_warmup_calibrates_pre_v_and_matches_new_frames_only(self):
        from h3_continuity import continuous_decode, learned_continuity

        gen = torch.Generator().manual_seed(707)
        total_frames = 73
        ctx_frames = 5
        ctx_tokens = timing.tokens_for_frames(ctx_frames)
        prev_v = torch.randn((1, 24, timing.tokens_for_frames(total_frames), 3, 4), generator=gen)
        prev_a = torch.randn((1, 32, 2, timing.ticks_for_frames(total_frames)), generator=gen) * 0.4
        cur_v = torch.randn((1, 24, timing.tokens_for_frames(total_frames), 3, 4), generator=gen)
        cur_a = torch.randn((1, 32, 2, timing.ticks_for_frames(total_frames)), generator=gen) * 0.4
        cur_v[:, :, :ctx_tokens] = prev_v[:, :, -ctx_tokens:]

        prev_v_orig = prev_v.clone()
        cur_v_orig = cur_v.clone()

        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": total_frames}, prev_v, prev_a)
        seg = nodes.SegmentPlan(seq, ctx_frames, timing.ticks_for_frames(ctx_frames), total_frames, (3, 4), None, None)
        samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}

        vae = _MockTemporalVAE()
        raw_full, _, _ = continuous_decode.decode_context_av(
            samples, vae, audio_vae=None, segment=seg, video_output="full_clip", vae_calibrator_strength=0.0
        )
        cal_full, _, info_full = continuous_decode.decode_context_av(
            samples, vae, audio_vae=None, segment=seg, video_output="full_clip", vae_calibrator_strength=1.0
        )
        cal_new, _, info_new = continuous_decode.decode_context_av(
            samples, vae, audio_vae=None, segment=seg, video_output="new_frames_only", vae_calibrator_strength=1.0
        )
        self.assertIn("5-token seam warm-up", info_full)
        self.assertIn("5-token prev warm-up", info_new)

        # Reference: concatenate 5-token pre_v + cur_v, then calibrate entire tensor with preserve_prefix_tokens=0
        _, calibrator = learned_continuity.load_vae_roundtrip_calibrator()
        pre_v = prev_v[:1, :, -7:-2]
        with torch.no_grad():
            expected_warmed = calibrator(torch.cat([pre_v, cur_v], dim=2), strength=1.0, preserve_prefix_tokens=0)
            # Also verify calibrating pre_v + cur_v differs from prepending raw pre_v after calibrating cur_v
            uncalibrated_pre_warmed = torch.cat([pre_v, calibrator(cur_v, strength=1.0, preserve_prefix_tokens=0)], dim=2)
        expected_full = vae.first_stage_model.decode_temporal(expected_warmed)[0].permute(1, 2, 3, 0)[17 : 17 + total_frames]
        wrong_full = vae.first_stage_model.decode_temporal(uncalibrated_pre_warmed)[0].permute(1, 2, 3, 0)[17 : 17 + total_frames]

        self.assertGreater(float((cal_full[:ctx_frames] - raw_full[:ctx_frames]).abs().max()), 1e-4)
        self.assertGreater(float((cal_full[:ctx_frames] - wrong_full[:ctx_frames]).abs().max()), 1e-4)
        self.assertLess(float((cal_full - expected_full).abs().max()), 1e-6)
        self.assertEqual(cal_new.shape[0], total_frames - ctx_frames)
        self.assertLess(float((cal_new - cal_full[ctx_frames:]).abs().max()), 1e-6)
        # Input tensors remain unmutated
        self.assertTrue(torch.equal(cur_v, cur_v_orig))
        self.assertTrue(torch.equal(prev_v, prev_v_orig))

    def test_vae_calibrator_5token_warmup_fallbacks_calibrate_video_alone(self):
        from h3_continuity import continuous_decode, learned_continuity

        gen = torch.Generator().manual_seed(808)
        total_frames = 73
        ctx_frames = 5
        cur_v = torch.randn((1, 24, timing.tokens_for_frames(total_frames), 3, 4), generator=gen)
        cur_a = torch.randn((1, 32, 2, timing.ticks_for_frames(total_frames)), generator=gen) * 0.4
        samples = {"samples": comfy.nested_tensor.NestedTensor((cur_v, cur_a))}
        vae = _MockTemporalVAE()

        _, calibrator = learned_continuity.load_vae_roundtrip_calibrator()
        with torch.no_grad():
            expected_z = calibrator(cur_v, strength=1.0, preserve_prefix_tokens=0)
        expected_full = vae.first_stage_model.decode_temporal(expected_z)[0].permute(1, 2, 3, 0)[:total_frames]

        fallback_cases = (
            ("missing_prev", None),
            ("short_prev", torch.randn((1, 24, 6, 3, 4), generator=gen)),
            ("spatial_mismatch", torch.randn((1, 24, 12, 4, 4), generator=gen)),
        )
        for label, bad_prev in fallback_cases:
            with self.subTest(case=label):
                seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": total_frames}, bad_prev, None)
                seg = nodes.SegmentPlan(seq, ctx_frames, 0, total_frames, (3, 4), None, None)
                cal_full, _, _ = continuous_decode.decode_context_av(
                    samples, vae, audio_vae=None, segment=seg, video_output="full_clip", vae_calibrator_strength=1.0
                )
                cal_new, _, _ = continuous_decode.decode_context_av(
                    samples, vae, audio_vae=None, segment=seg, video_output="new_frames_only", vae_calibrator_strength=1.0
                )
                self.assertLess(float((cal_full - expected_full).abs().max()), 1e-6)
                self.assertLess(float((cal_new - cal_full[ctx_frames:]).abs().max()), 1e-6)


if __name__ == "__main__":
    unittest.main()
