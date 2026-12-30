import json
import unittest

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
import comfy.nested_tensor
from h3_continuity import latents, nodes, protection, timeline, timing
from h3_continuity.timeline_api import contracts


def _empty_av_latent(frames=124, h=8, w=8, seed=1):
    gen = torch.Generator().manual_seed(seed)
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    video = torch.randn((1, 24, tokens, h, w), generator=gen)
    audio = torch.randn((1, 32, 2, ticks), generator=gen)
    return {"samples": comfy.nested_tensor.NestedTensor((video, audio))}, video, audio


def _empty_cond():
    return [[torch.zeros((1, 4, 8)), {"pooled_output": None}]]


class AudioNativeGuideTest(unittest.TestCase):
    def test_timeline_parse_layout_key_and_contract_schema(self):
        self.assertEqual(timeline.AUDIO_CONTINUATION_MODES, ("freeze", "guide"))

        base_doc = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 107, "prompt": "One.", "seed": 1},
                {"id": "b2", "frames": 107, "prompt": "Two.", "seed": 2},
                {"id": "b3", "frames": 107, "prompt": "Three.", "seed": 3, "cut": True},
            ],
        }
        parsed_default = timeline.parse(json.dumps(base_doc))
        self.assertEqual(parsed_default.audio_continuation, "freeze")

        guide_doc = {**base_doc, "audio_continuation": "guide", "audio_feather": 6}
        parsed_guide = timeline.parse(json.dumps(guide_doc))
        self.assertEqual(parsed_guide.audio_continuation, "guide")

        # layout_key: fresh and cut boxes ignore audio_continuation; continuing box hashes it and ignores audio_feather
        self.assertEqual(timeline.layout_key(parsed_default, 0, 39), timeline.layout_key(parsed_guide, 0, 39))
        self.assertEqual(timeline.layout_key(parsed_default, 2, 39), timeline.layout_key(parsed_guide, 2, 39))
        self.assertNotEqual(timeline.layout_key(parsed_default, 1, 39), timeline.layout_key(parsed_guide, 1, 39))

        guide_no_feather = timeline.parse(json.dumps({**base_doc, "audio_continuation": "guide"}))
        self.assertEqual(timeline.layout_key(parsed_guide, 1, 39), timeline.layout_key(guide_no_feather, 1, 39))

        for bad in ("invalid", True, 1, None):
            with self.assertRaises(ValueError):
                timeline.parse(json.dumps({**base_doc, "audio_continuation": bad}))

        # JSON schema contract
        validator = contracts._VALIDATORS["timeline"]
        self.assertEqual(list(validator.iter_errors(guide_doc)), [])
        self.assertNotEqual(list(validator.iter_errors({**base_doc, "audio_continuation": "bogus"})), [])

    def test_build_continuation_guide_mode_keeps_video_frozen_and_audio_free(self):
        _, prev_v, prev_a = _empty_av_latent(124, seed=10)
        lat, orig_v, orig_a = _empty_av_latent(124, seed=20)

        out, carried_v, carried_a, ticks = latents.build_continuation(
            lat, prev_v, prev_a, 39, carry_audio=True, audio_continuation="guide"
        )
        v_out, a_out = out["samples"].tensors
        v_mask, a_mask = out["noise_mask"].tensors

        ctx_tokens = timing.tokens_for_frames(39)
        self.assertTrue(torch.equal(v_out[:, :, :ctx_tokens], prev_v[:, :, -ctx_tokens:]))
        self.assertEqual(float(v_mask[:, :, :ctx_tokens].max()), 0.0)
        self.assertEqual(float(v_mask[:, :, ctx_tokens:].min()), 1.0)
        # Audio stays completely unmasked and untouched in guide mode
        self.assertEqual(float(a_mask.min()), 1.0)
        self.assertTrue(torch.equal(a_out, orig_a))
        self.assertIsNotNone(carried_v)
        self.assertIsNone(carried_a)
        self.assertEqual(ticks, timing.ticks_for_frames(39))

    def test_prepare_segment_injects_cond_audio_survives_drop_guides_and_respects_audio_context(self):
        _, prev_v, prev_a = _empty_av_latent(124, seed=30)
        lat, _, _ = _empty_av_latent(124, seed=40)
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 124}, prev_v, prev_a)

        # Case 1: full audio context (target_start = 0 -> resolved_frame_index = 0)
        pos = _empty_cond()
        pos[0][1]["minimax_keyframes"] = [{"resolved_frame_index": 5, "latent": torch.zeros((1, 24, 1, 8, 8))}]
        neg = _empty_cond()
        out, pos_out, neg_out, plan, removed = nodes.prepare_segment(
            seq, lat, 39, carry_audio=True, positive=pos, negative=neg, audio_continuation="guide"
        )
        self.assertEqual(removed, 1)  # video guide at frame 5 removed
        self.assertIsNone(plan.carried_audio)
        self.assertEqual(plan.carried_ticks, timing.ticks_for_frames(39))
        self.assertEqual(plan.audio_continuation, "guide")
        kfs = pos_out[0][1].get("minimax_keyframes", [])
        self.assertEqual(len(kfs), 1)
        self.assertEqual(kfs[0]["resolved_frame_index"], 0)
        self.assertIn("audio_latent", kfs[0])
        self.assertEqual(kfs[0]["audio_latent"].shape[-1], timing.ticks_for_frames(39))
        # Negative stays clean (matching MiniMaxH3AddGuide CFG convention)
        self.assertNotIn("minimax_keyframes", neg_out[0][1])

        # Downstream drop_guides_before(pos_out, 0, end_frame) and drop_guides_before(pos_out, 39) keep audio-only guides
        kept_end, rem_end = latents.drop_guides_before(pos_out, 0, 85)
        self.assertEqual(rem_end, 0)
        self.assertEqual(len(kept_end[0][1]["minimax_keyframes"]), 1)
        kept_start, rem_start = latents.drop_guides_before(pos_out, 39)
        self.assertEqual(rem_start, 0)
        self.assertEqual(len(kept_start[0][1]["minimax_keyframes"]), 1)

        # Case 2: shorter audio_context_frames=22 inside context_frames=39 -> target_start = 65 - 37 = 28 -> 28 * 0.6 = 16.8
        _, pos_short, _, plan_short, _ = nodes.prepare_segment(
            seq, lat, 39, carry_audio=True, positive=_empty_cond(), negative=_empty_cond(),
            audio_context_frames=22, audio_continuation="guide"
        )
        kf_short = pos_short[0][1]["minimax_keyframes"][0]
        self.assertAlmostEqual(kf_short["resolved_frame_index"], 28 * 0.6, places=6)
        self.assertEqual(kf_short["audio_latent"].shape[-1], 37)
        self.assertEqual(plan_short.carried_audio_start, 28)

    def test_carried_difference_and_protection_validate_save_allow_free_audio_with_zero_video_err(self):
        _, prev_v, prev_a = _empty_av_latent(124, seed=50)
        lat, _, _ = _empty_av_latent(124, seed=60)
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 124}, prev_v, prev_a)
        out, _, _, plan, _ = nodes.prepare_segment(
            seq, lat, 39, carry_audio=True, positive=_empty_cond(), negative=_empty_cond(), audio_continuation="guide"
        )
        sampled_v, sampled_a = out["samples"].tensors
        # Simulate completely regenerated free audio while carried video stays bit-exact
        new_audio = sampled_a + 2.5
        drift = latents.carried_difference(sampled_v, new_audio, plan.carried_video, plan.carried_audio,
                                           audio_start=plan.carried_audio_start)
        self.assertEqual(drift, 0.0)

        # protection.prepare_latent & protection._restored verify carried video while leaving free audio untouched
        prepared, _ = protection.prepare_latent(out, plan)
        self.assertIsNotNone(prepared)
        mutated_v = sampled_v.clone()
        mutated_v[:, :, :2] += 9.0
        restored = protection._restored(
            comfy.nested_tensor.NestedTensor((mutated_v, new_audio)),
            (tuple(mutated_v.shape), tuple(new_audio.shape)),
            plan,
            plan.carried_video,
            None,
            internal=False,
        )
        rv, ra = restored.tensors
        self.assertEqual(float((rv[:, :, : plan.carried_video.shape[2]] - plan.carried_video).abs().max()), 0.0)
        self.assertTrue(torch.equal(ra, new_audio))

    def test_build_ending_guide_mode_leaves_tail_audio_free(self):
        lat, _, orig_a = _empty_av_latent(124, seed=70)
        _, next_v, next_a = _empty_av_latent(124, seed=80)
        out, ending_v, ending_a = latents.build_ending(
            lat, next_v, next_a, 39, carry_audio=True, start_frames=0, audio_continuation="guide"
        )
        _, a_out = out["samples"].tensors
        v_mask, a_mask = out["noise_mask"].tensors
        ctx_tokens = timing.tokens_for_frames(39)
        self.assertIsNotNone(ending_v)
        self.assertIsNone(ending_a)
        self.assertEqual(float(v_mask[:, :, -ctx_tokens:].max()), 0.0)
        self.assertEqual(float(a_mask.min()), 1.0)
        self.assertTrue(torch.equal(a_out, orig_a))

    def test_stitch_audio_latents_adaptive_crossfade_exact_and_non_duplicating(self):
        # 1. Exact match (max_diff <= 1e-5) -> bit-exact slice, crossfaded=False
        _, v1, a1 = _empty_av_latent(124, seed=100)
        _, v2, a2 = _empty_av_latent(124, seed=101)
        ov = timing.ticks_for_frames(39)  # 65
        a2_frozen = a2.clone()
        a2_frozen[..., :ov] = a1[..., -ov:]
        stitched, faded = latents.stitch_audio_latents(a1, a2_frozen, 124, 39)
        self.assertFalse(faded)
        self.assertEqual(stitched.shape[-1], a1.shape[-1] + a2.shape[-1] - ov)
        self.assertTrue(torch.equal(stitched[..., : a1.shape[-1]], a1))
        self.assertTrue(torch.equal(stitched[..., a1.shape[-1] :], a2_frozen[..., ov:]))

        # 2. Diverged overlap (guide / feather) -> 4-tick raised-cosine blend right before seam, crossfaded=True
        a1_const = torch.zeros((1, 32, 2, 207))
        a2_const = torch.ones((1, 32, 2, 207))
        stitched_div, faded_div = latents.stitch_audio_latents(a1_const, a2_const, 124, 39)
        self.assertTrue(faded_div)
        self.assertEqual(stitched_div.shape[-1], 207 + 207 - 65)
        # Before the 4-tick blend zone: pure prev (0.0); after seam: pure cur (1.0)
        self.assertEqual(float(stitched_div[..., : 207 - 4].abs().max()), 0.0)
        self.assertEqual(float((stitched_div[..., 207:] - 1.0).abs().max()), 0.0)
        ramp = stitched_div[0, 0, 0, 207 - 4 : 207].tolist()
        self.assertTrue(all(0.0 < ramp[i] < ramp[i + 1] < 1.0 for i in range(3)), f"bad ramp: {ramp}")

        # 3. Rare 73f + 5f context case: tail_start=113, ov=8, prev_ticks=122 -> prev_head_end=121 (no duplicate tick 121)
        _, v73, a73 = _empty_av_latent(73, seed=102)
        _, v73_b, a73_b = _empty_av_latent(73, seed=103)
        a73_b_frozen = a73_b.clone()
        a73_b_frozen[..., :8] = a73[..., 113:121]
        stitched_73, faded_73 = latents.stitch_audio_latents(a73, a73_b_frozen, 73, 5)
        self.assertFalse(faded_73)
        self.assertEqual(stitched_73.shape[-1], 121 + (122 - 8))

        # 4. join_chain uses adaptive crossfade and rational cumulative tick phase (124+85=209f -> 348 ticks)
        joined = latents.join_chain([(v1, a1_const, 0), (v2, a2_const, 39)])
        jv, ja = joined.tensors
        self.assertEqual(jv.shape[2], v1.shape[2] + v2.shape[2] - timing.tokens_for_frames(39))
        self.assertEqual(ja.shape[-1], timing.cumulative_ticks_for_frames(124 + 85))

        # 5. Multi-clip (4+ segments) stitch_scene_latents tracks rational cumulative ticks (379f -> 632 ticks)
        _, v3, _ = _empty_av_latent(124, seed=104)
        _, v4, _ = _empty_av_latent(124, seed=105)
        a3_frozen = a2_frozen.clone()
        a3_frozen[..., :ov] = a2_frozen[..., -ov:]
        a4_frozen = a3_frozen.clone()
        a4_frozen[..., :ov] = a3_frozen[..., -ov:]
        sv4, sa4, stats4 = latents.stitch_scene_latents([
            (v1, a1, 0),
            (v2, a2_frozen, 39),
            (v3, a3_frozen, 39),
            (v4, a4_frozen, 39),
        ])
        expected_ticks_4 = timing.cumulative_ticks_for_frames(124 + 3 * (124 - 39))  # 632 ticks
        self.assertEqual(sa4.shape[-1], expected_ticks_4)
        # Legacy fixed-ov carry shifts by 1 tick at seam 1 (ov=66 vs 65) and matches exactly on seams 2-3
        self.assertEqual(stats4["crossfaded_seams"], 1)
        self.assertEqual(stats4["exact_seams"], 2)
        self.assertEqual(sv4.shape[2], 37 + 3 * (37 - 12))

    def test_prepare_segment_guide_requires_positive_conditioning(self):
        lat, v_prev, a_prev = _empty_av_latent(124, seed=110)
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 124}, v_prev, a_prev)
        with self.assertRaises(ValueError):
            nodes.prepare_segment(
                seq, lat, 39, carry_audio=True, positive=None, negative=None, audio_continuation="guide"
            )


if __name__ == "__main__":
    unittest.main()
