import copy
import json
import unittest
from types import SimpleNamespace

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
import comfy.nested_tensor
from h3_continuity import generative_extend as ge
from h3_continuity import latents, timeline, timing
from h3_continuity.timeline_api import contracts, operations, service


def _make_av_latent(frames: int = 73, h: int = 6, w: int = 8, seed: int = 1):
    gen = torch.Generator().manual_seed(seed)
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    video = torch.randn((1, 24, tokens, h, w), generator=gen)
    audio = torch.randn((1, 32, 2, ticks), generator=gen)
    return {"samples": comfy.nested_tensor.NestedTensor((video, audio))}, video, audio


def _empty_cond():
    return [[torch.zeros((1, 4, 8)), {"pooled_output": None}]]


class _StubBigVGANAuxVAE:
    audio_sample_rate = 32000
    upscale_ratio = 800

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        # Linear deterministic synthesis [B, L, 2] proportional to 40 Hz latent channel 0
        b, _c, _s, ticks = z.shape
        expanded = z[:, 0, :2, :].repeat_interleave(self.upscale_ratio, dim=-1)  # [B, 2, L]
        return torch.tanh(expanded.movedim(1, -1))


class GenerativeExtendPlanTest(unittest.TestCase):
    def test_tail_handle_reveal_partial_and_full_without_generation(self):
        partial = ge.plan_generative_extend(90, "tail", 12, trim_in=5, trim_out=60)
        self.assertEqual(partial.mode, "handle_reveal")
        self.assertFalse(partial.needs_generation)
        self.assertEqual(partial.revealed_handle_frames, 12)
        self.assertEqual(partial.generated_new_frames, 0)
        self.assertEqual(partial.new_trim_in, 5)
        self.assertEqual(partial.new_trim_out, 72)
        self.assertEqual(partial.visible_frames_before, 55)
        self.assertEqual(partial.visible_frames_after, 67)
        self.assertEqual(partial.effective_added_frames, 12)
        self.assertIsNone(partial.to_box_spec())

        full = ge.plan_generative_extend(90, "tail", 30, trim_in=5, trim_out=60)
        self.assertEqual(full.mode, "handle_reveal")
        self.assertFalse(full.needs_generation)
        self.assertEqual(full.revealed_handle_frames, 30)
        self.assertIsNone(full.new_trim_out)
        self.assertEqual(full.visible_frames_after, 85)
        self.assertEqual(full.effective_added_frames, 30)

    def test_head_handle_reveal_partial_and_full_including_continuing_clip(self):
        partial = ge.plan_generative_extend(90, "head", 10, trim_in=25, trim_out=80, fresh=False)
        self.assertEqual(partial.mode, "handle_reveal")
        self.assertFalse(partial.needs_generation)
        self.assertEqual(partial.revealed_handle_frames, 10)
        self.assertEqual(partial.new_trim_in, 15)
        self.assertEqual(partial.new_trim_out, 80)
        self.assertEqual(partial.effective_added_frames, 10)

        full = ge.plan_generative_extend(90, "head", 25, trim_in=25, trim_out=80, fresh=False)
        self.assertFalse(full.needs_generation)
        self.assertEqual(full.new_trim_in, 0)
        self.assertEqual(full.new_trim_out, 80)
        self.assertEqual(full.effective_added_frames, 25)

    def test_tail_combined_reveal_and_generative_snapping_grid_vs_exact(self):
        # 73f rendered, trim_out=63 -> 10f tail handle; delta=20 -> 10f revealed + 10f generative -> 17f generated
        grid_plan = ge.plan_generative_extend(73, "tail", 20, trim_in=3, trim_out=63, snap_mode="grid")
        self.assertEqual(grid_plan.mode, "tail_continuation")
        self.assertTrue(grid_plan.needs_generation)
        self.assertEqual(grid_plan.revealed_handle_frames, 10)
        self.assertEqual(grid_plan.generative_requested_frames, 10)
        self.assertEqual(grid_plan.generated_new_frames, 17)
        self.assertEqual(grid_plan.generated_new_tokens, 5)
        self.assertEqual(grid_plan.new_box_frames, 90)
        self.assertIsNone(grid_plan.new_trim_out)
        self.assertEqual(grid_plan.effective_added_frames, 27)
        self.assertEqual(grid_plan.anchor_context_frames, 39)
        self.assertEqual(grid_plan.run_total_frames, 56)

        exact_plan = ge.plan_generative_extend(73, "tail", 20, trim_in=3, trim_out=63, snap_mode="exact")
        self.assertTrue(exact_plan.needs_generation)
        self.assertEqual(exact_plan.generated_new_frames, 17)
        self.assertEqual(exact_plan.new_box_frames, 90)
        self.assertEqual(exact_plan.new_trim_out, 83)
        self.assertEqual(exact_plan.visible_frames_before, 60)
        self.assertEqual(exact_plan.visible_frames_after, 80)
        self.assertEqual(exact_plan.effective_added_frames, 20)

        # Continuing clip (17k grid: 68f -> 85f / 102f)
        cont_plan = ge.plan_generative_extend(68, "tail", 20, fresh=False, snap_mode="grid")
        self.assertEqual(cont_plan.generated_new_frames, 34)
        self.assertEqual(cont_plan.new_box_frames, 102)
        self.assertEqual(cont_plan.effective_added_frames, 34)

    def test_head_combined_reveal_and_precursor_snapping_grid_vs_exact(self):
        # 73f rendered, trim_in=8, trim_out=65 (visible=57); delta=18 -> 8f revealed + 10f precursor -> 17f generated
        grid_plan = ge.plan_generative_extend(73, "head", 18, trim_in=8, trim_out=65, snap_mode="grid")
        self.assertEqual(grid_plan.mode, "head_precursor")
        self.assertTrue(grid_plan.needs_generation)
        self.assertEqual(grid_plan.revealed_handle_frames, 8)
        self.assertEqual(grid_plan.generated_new_frames, 17)
        self.assertEqual(grid_plan.head_frame_shift, 17)
        self.assertEqual(grid_plan.new_box_frames, 90)
        self.assertEqual(grid_plan.new_trim_in, 0)
        self.assertEqual(grid_plan.new_trim_out, 82)
        self.assertEqual(grid_plan.effective_added_frames, 25)

        exact_plan = ge.plan_generative_extend(73, "head", 18, trim_in=8, trim_out=65, snap_mode="exact")
        self.assertTrue(exact_plan.needs_generation)
        self.assertEqual(exact_plan.generated_new_frames, 17)
        self.assertEqual(exact_plan.head_frame_shift, 17)
        self.assertEqual(exact_plan.new_box_frames, 90)
        self.assertEqual(exact_plan.new_trim_in, 7)
        self.assertEqual(exact_plan.new_trim_out, 82)
        self.assertEqual(exact_plan.visible_frames_after, 75)
        self.assertEqual(exact_plan.effective_added_frames, 18)

    def test_anchor_clamping_and_validation_guards(self):
        # Short 22f clip clamps default 39f context down to 22f automatically
        short_plan = ge.plan_generative_extend(22, "head", 17, context_frames=39)
        self.assertEqual(short_plan.anchor_context_frames, 22)
        self.assertEqual(short_plan.anchor_tokens, 7)
        self.assertEqual(short_plan.run_total_frames, 39)

        # Near-ceiling extension shrinks anchor 39 -> 22 to fit max_frames=362 (22 + 340 = 362)
        near_max = ge.plan_generative_extend(22, "tail", 340, context_frames=39, max_frames=362)
        self.assertEqual(near_max.anchor_context_frames, 22)
        self.assertEqual(near_max.run_total_frames, 362)

        # Reject generative head extend before frame 0 on non-fresh continuing clip
        with self.assertRaisesRegex(ValueError, "fresh clip"):
            ge.plan_generative_extend(68, "head", 17, fresh=False)

        # Reject imported / freeze beyond handle, while allowing pure handle reveal
        reveal_imp = ge.plan_generative_extend(48, "tail", 5, trim_out=40, imported=True)
        self.assertFalse(reveal_imp.needs_generation)
        with self.assertRaisesRegex(ValueError, "imported or freeze-frame"):
            ge.plan_generative_extend(48, "tail", 10, trim_out=45, imported=True)
        with self.assertRaisesRegex(ValueError, "imported or freeze-frame"):
            ge.plan_generative_extend(24, "head", 5, has_freeze=True)

        # Reject off-grid context_frames and ceiling overflow
        with self.assertRaisesRegex(ValueError, "17k\\+5"):
            ge.plan_generative_extend(73, "tail", 17, context_frames=24)
        with self.assertRaisesRegex(ValueError, "exceeds H3 box limit"):
            ge.plan_generative_extend(345, "tail", 34, max_frames=362)


class GenerativeExtendLatentBuildersTest(unittest.TestCase):
    def test_build_head_pre_extend_latent_suffix_mask_zero_and_guide_audio(self):
        _, base_v, base_a = _make_av_latent(73, seed=11)
        res = ge.build_head_pre_extend_latent(base_v, base_a, 25, context_frames=39, carry_audio=True)
        v_out, a_out = res["samples"].tensors
        v_mask, a_mask = res["noise_mask"].tensors

        # 25f -> generated_new_frames=34 (10 tokens), anchor=39 (12 tokens), run_total=73 (22 tokens)
        self.assertEqual(res["generated_new_frames"], 34)
        self.assertEqual(res["generated_new_tokens"], 10)
        self.assertEqual(res["anchor_tokens"], 12)
        self.assertEqual(v_out.shape[2], 22)

        # Suffix tokens [-12:] are frozen to opening 12 tokens of base_v with strictly binary mask 0.0
        self.assertTrue(torch.equal(v_out[:, :, -12:], base_v[:, :, :12]))
        self.assertEqual(float(v_mask[:, :, -12:].max()), 0.0)
        self.assertEqual(float(v_mask[:, :, :10].min()), 1.0)
        unique_mask_vals = set(v_mask.unique().tolist())
        self.assertEqual(unique_mask_vals, {0.0, 1.0})

        # Frozen suffix audio check + BigVGAN lookahead halo
        a_start = res["audio_anchor_start_tick"]
        anchor_ticks = timing.ticks_for_frames(39)
        self.assertTrue(torch.equal(a_out[..., a_start : a_start + anchor_ticks], base_a[..., :anchor_ticks]))
        self.assertEqual(float(a_mask[..., a_start : a_start + anchor_ticks].max()), 0.0)
        self.assertEqual(float(a_mask[..., :a_start].min()), 1.0)
        self.assertEqual(res["halo_append_audio"].shape[-1], 40)
        self.assertTrue(torch.equal(res["halo_append_audio"], base_a[..., :40]))

        # Guide audio continuation mode injects cond_audio keyframe at audio_anchor_start * (24/40) and keeps audio free
        res_guide = ge.build_head_pre_extend_latent(
            base_v, base_a, 17, context_frames=22, audio_continuation="guide", positive=_empty_cond()
        )
        _, a_mask_g = res_guide["noise_mask"].tensors
        self.assertEqual(float(a_mask_g.min()), 1.0)
        kfs = res_guide["positive"][0][1]["minimax_keyframes"]
        self.assertEqual(len(kfs), 1)
        expected_rfi = res_guide["audio_anchor_start_tick"] * (timing.FPS / timing.AUDIO_TICKS_PER_SECOND)
        self.assertAlmostEqual(kfs[0]["resolved_frame_index"], expected_rfi, places=6)
        self.assertEqual(kfs[0]["audio_latent"].shape[-1], timing.ticks_for_frames(22))

    def test_build_tail_extend_latent_prefix_mask_feather_guide_and_halo(self):
        base_dict, base_v, base_a = _make_av_latent(90, seed=22)
        res = ge.build_tail_extend_latent(base_dict, None, 17, context_frames=39, audio_feather=4)
        v_out, a_out = res["samples"].tensors
        v_mask, a_mask = res["noise_mask"].tensors

        self.assertEqual(res["generated_new_frames"], 17)
        self.assertEqual(res["run_total_frames"], 56)
        self.assertTrue(torch.equal(v_out[:, :, :12], base_v[:, :, -12:]))
        self.assertEqual(float(v_mask[:, :, :12].max()), 0.0)
        self.assertEqual(float(v_mask[:, :, 12:].min()), 1.0)
        self.assertEqual(res["halo_prepend_audio"].shape[-1], 40)
        self.assertTrue(torch.equal(res["halo_prepend_audio"], base_a[..., -40:]))
        # Cosine feather ramp at end of carried audio ticks
        ov_ticks = timing.ticks_for_frames(39)
        self.assertEqual(float(a_mask[..., : ov_ticks - 4].max()), 0.0)
        self.assertGreater(float(a_mask[..., ov_ticks - 1].min()), 0.0)
        self.assertEqual(float(a_mask[..., ov_ticks:].min()), 1.0)

        res_guide = ge.build_tail_extend_latent(
            base_v, base_a, 17, context_frames=22, audio_continuation="guide", positive=_empty_cond()
        )
        kfs = res_guide["positive"][0][1]["minimax_keyframes"]
        self.assertEqual(kfs[0]["resolved_frame_index"], 0)
        self.assertEqual(kfs[0]["audio_latent"].shape[-1], timing.ticks_for_frames(22))

    def test_lossless_token_stitch_identity_across_phase_combinations_and_halo_decode(self):
        # Covers all 40 Hz tick rounding residues (including 56f + 17f = 73f -> 122 ticks)
        cases = [
            (56, 17, 39),
            (73, 17, 39),
            (73, 34, 22),
            (90, 51, 39),
            (22, 17, 22),
        ]
        stub_vae = _StubBigVGANAuxVAE()
        for base_f, ext_f, ctx_f in cases:
            with self.subTest(base_f=base_f, ext_f=ext_f, ctx_f=ctx_f):
                _, base_v, base_a = _make_av_latent(base_f, seed=base_f + ext_f)

                # 1. Head Pre-Extend + build_headless_stitch_latents
                head_prep = ge.build_head_pre_extend_latent(base_v, base_a, ext_f, context_frames=ctx_f)
                hv, ha = head_prep["samples"].tensors
                hvm, ham = head_prep["noise_mask"].tensors
                gen = torch.Generator().manual_seed(900 + base_f)
                sampled_hv = hv * (1.0 - hvm) + torch.randn_like(hv).normal_(generator=gen) * hvm
                sampled_ha = ha * (1.0 - ham) + torch.randn_like(ha).normal_(generator=gen) * ham

                head_stitched = ge.build_headless_stitch_latents(
                    base_v, base_a, sampled_hv, sampled_ha, context_frames=ctx_f
                )
                sv_h, sa_h = latents.split_h3_latent(head_stitched, "test")
                new_toks = head_prep["generated_new_tokens"]
                self.assertEqual(head_stitched["stitched_frames"], base_f + ext_f)
                self.assertEqual(head_stitched["added_tokens"], new_toks)
                self.assertEqual(head_stitched["anchor_max_diff"], 0.0)
                self.assertFalse(head_stitched["audio_crossfaded"])
                # Lossless bit-exact token identity on both precursor lead-in and entire original clip
                self.assertTrue(torch.equal(sv_h[:, :, :new_toks], sampled_hv[:, :, :new_toks]))
                self.assertTrue(torch.equal(sv_h[:, :, new_toks:], base_v))
                # Valid 17k+5 & 40 Hz windowing across the entire stitched latent
                self.assertEqual(sa_h.shape[-1], timing.ticks_for_frames(base_f + ext_f))
                w_v, w_a = latents.window(sv_h, sa_h, 0, base_f + ext_f)
                self.assertEqual(w_v.shape[2], sv_h.shape[2])
                self.assertEqual(w_a.shape[-1], sa_h.shape[-1])

                # BigVGAN Halo audio decode
                wave, sr = ge.decode_extended_audio_halo(
                    stub_vae, sa_h, core_ticks=64, halo_ticks=40, append_latent=head_prep["halo_append_audio"]
                )
                self.assertEqual(sr, 32000)
                self.assertEqual(wave.shape, (2, sa_h.shape[-1] * 800))

                # 2. Tail Extend + stitch_extended_latents (including 2-dict convenience call & diverged audio)
                tail_prep = ge.build_tail_extend_latent(
                    base_v, base_a, ext_f, context_frames=ctx_f, audio_continuation="guide"
                )
                tv, ta = tail_prep["samples"].tensors
                tvm, _ = tail_prep["noise_mask"].tensors
                sampled_tv = tv * (1.0 - tvm) + torch.randn_like(tv) * tvm
                sampled_ta = torch.ones_like(ta) * 3.0  # diverged from base_a -> triggers 4-tick cosine crossfade

                tail_stitched = ge.stitch_extended_latents(
                    {"samples": comfy.nested_tensor.NestedTensor((base_v, base_a))},
                    {"samples": comfy.nested_tensor.NestedTensor((sampled_tv, sampled_ta))},
                    direction="tail",
                    context_frames=ctx_f,
                )
                sv_t, sa_t = latents.split_h3_latent(tail_stitched, "test")
                anchor_toks = tail_prep["anchor_tokens"]
                self.assertEqual(tail_stitched["stitched_frames"], base_f + ext_f)
                self.assertTrue(tail_stitched["audio_crossfaded"])
                self.assertTrue(torch.equal(sv_t[:, :, : base_v.shape[2]], base_v))
                self.assertTrue(torch.equal(sv_t[:, :, base_v.shape[2] :], sampled_tv[:, :, anchor_toks:]))
                self.assertEqual(sa_t.shape[-1], timing.ticks_for_frames(base_f + ext_f))


class GenerativeExtendTimelineIntegrationTest(unittest.TestCase):
    def test_linear_and_multitrack_ripple_coordinate_shifts_and_timeline_parse(self):
        # 1. Linear timeline: head pre-extend on b1 shifts patches/plate_changes/memories by +17 and ripples markers;
        #    exact tail extend on b1 leaves zero dropped_frames conflict with continuing b2!
        doc = {
            "settings": {"context_frames": 39, "carry_audio": True},
            "timeline": {
                "version": 1,
                "plates": [
                    {
                        "id": "rev1",
                        "slot": "image1",
                        "image": {"type": "output", "subfolder": "h3_previews", "filename": "plate_a.png"},
                    }
                ],
                "markers": [
                    {"id": "m_inside_b1", "frame": 20, "label": "Action"},
                    {"id": "m_in_b2", "frame": 90, "label": "Follow"},
                ],
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 73,
                        "seed": 42,
                        "prompt": "Opening @image1",
                        "patches": [
                            {"id": "p1", "kind": "ai_chunk", "in_frame": 17, "out_frame": 39, "snapped_start": 17, "snapped_end": 39}
                        ],
                        "plate_changes": [{"slot": "image1", "frame": 12, "revision": "rev1"}],
                    },
                    {
                        "id": "b2",
                        "frames": 68,
                        "seed": 43,
                        "cut": False,
                        "prompt": "Continues seamlessly",
                    },
                    {
                        "id": "b3",
                        "frames": 73,
                        "seed": 44,
                        "cut": True,
                        "memory": "selected",
                        "memories": [{"box": "b1", "frame": 10, "label": "opening callback"}],
                        "prompt": "Cutaway",
                    },
                ],
            },
        }
        head_plan = operations.extend_clip(doc, box_id="b1", direction="head", delta_frames=12, snap_mode="exact")
        self.assertEqual(head_plan.head_frame_shift, 17)
        self.assertEqual(head_plan.effective_added_frames, 12)
        b1 = doc["timeline"]["boxes"][0]
        self.assertEqual(b1["frames"], 90)
        self.assertEqual(b1["trim_in"], 5)
        self.assertEqual(b1["patches"][0]["in_frame"], 34)
        self.assertEqual(b1["patches"][0]["out_frame"], 56)
        self.assertEqual(b1["plate_changes"][0]["frame"], 29)
        self.assertEqual(doc["timeline"]["boxes"][2]["memories"][0]["frame"], 27)
        self.assertEqual([m["frame"] for m in doc["timeline"]["markers"]], [32, 102])

        # Exact tail extend on b1 after the pending head extend renders, followed by continuing b2:
        # parses & computes box_length with zero drop_conflict!
        tail_plan = operations.extend_clip(
            doc,
            box_id="b1",
            direction="tail",
            delta_frames=10,
            snap_mode="exact",
            rendered_extend_done=ge.spec_fingerprint(b1["generative_extend"]),
        )
        self.assertEqual(tail_plan.effective_added_frames, 10)
        self.assertEqual(b1["frames"], 107)
        self.assertEqual(b1["trim_out"], 100)
        parsed = timeline.parse(json.dumps(doc["timeline"]))
        self.assertEqual(timeline.visible_frames(parsed, 0), 95)  # 73 + 12 + 10
        self.assertEqual(timeline.box_length(parsed, 1, 39), (68, 39))
        # Contract schema validates box.generative_extend
        self.assertEqual(list(contracts._VALIDATORS["timeline"].iter_errors(doc["timeline"])), [])

    def test_multitrack_ripple_vs_non_ripple_gap_and_collision(self):
        doc = {
            "settings": {"context_frames": 39},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1"],
                "tracks": [
                    {"id": "v1", "type": "video", "name": "Video 1"},
                    {"id": "v2", "type": "video", "name": "Video 2"},
                ],
                "boxes": [
                    {"id": "a1", "track": "v1", "start": 0, "frames": 73, "cut": True, "prompt": "A1"},
                    {"id": "a2", "track": "v1", "start": 73, "frames": 68, "cut": False, "prompt": "A2"},
                    {"id": "a3", "track": "v1", "start": 180, "frames": 73, "cut": True, "prompt": "A3 after gap"},
                    {"id": "b_parallel", "track": "v2", "start": 100, "frames": 73, "cut": True, "prompt": "V2"},
                ],
            },
        }
        # ripple=False on a1 collides with adjacent a2
        with self.assertRaises(contracts.APIError) as err:
            operations.extend_clip(copy.deepcopy(doc), box_id="a1", direction="tail", delta_frames=17, ripple=False)
        self.assertEqual(err.exception.code, "invalid_arguments")

        # ripple=True on a1 shifts a2 and a3 on v1 by +17 while leaving parallel track v2 untouched
        operations.extend_clip(doc, box_id="a1", direction="tail", delta_frames=17, ripple=True)
        by_id = {b["id"]: b for b in doc["timeline"]["boxes"]}
        self.assertEqual(by_id["a2"]["start"], 90)
        self.assertEqual(by_id["a3"]["start"], 197)
        self.assertEqual(by_id["b_parallel"]["start"], 100)

        # Head pre-extend on a3 with ripple=False rolls a3.start leftward into the [158, 197) gap!
        operations.extend_clip(doc, box_id="a3", direction="head", delta_frames=17, ripple=False)
        self.assertEqual(by_id["a3"]["start"], 180)
        self.assertEqual(by_id["a3"]["frames"], 90)
        parsed = timeline.parse(json.dumps(doc["timeline"]))
        self.assertEqual(parsed.placements["a3"]["end"], 270)

        # Capabilities advertise generative_extend limits
        api = service.TimelineAPI(None, SimpleNamespace(list=lambda: []), None)
        limits = api.capabilities()["limits"]
        self.assertEqual(limits["generative_extend_directions"], ["head", "tail"])
        self.assertEqual(limits["generative_extend_snap_modes"], ["grid", "exact"])

    def test_timeline_api_service_extend_clip_end_to_end_with_records(self):
        import tempfile
        from h3_continuity.timeline_api.records import Records

        with tempfile.TemporaryDirectory() as tmp:
            rec = Records(tmp)
            fake_profile = {"id": "p_default", "sha256": "0" * 64}
            fake_profiles = SimpleNamespace(
                list=lambda: [fake_profile],
                get=lambda pid, sha=None: fake_profile,
                prepare=lambda prof, seq, body, resolved: {
                    "name": seq,
                    "timeline": copy.deepcopy(body["timeline"]),
                    "settings": copy.deepcopy(body.get("settings") or {"context_frames": 39}),
                    "boxes": [],
                    "fingerprint": "f" * 64,
                },
            )
            fake_assets = SimpleNamespace(resolve=lambda assets, tl, prof: [])
            api = service.TimelineAPI(rec, fake_profiles, fake_assets)

            created = api.create_project(
                {
                    "name": "Extend Demo",
                    "profile": "p_default",
                    "settings": {"context_frames": 39, "carry_audio": True},
                    "timeline": {
                        "version": 1,
                        "boxes": [{"id": "b1", "frames": 73, "seed": 99, "prompt": "Hero stands on rooftop"}],
                    },
                },
                "idem_key_1",
            )
            self.assertEqual(created["revision"], 1)

            extended = api.extend_clip(
                created["id"],
                {
                    "expected_revision": 1,
                    "box_id": "b1",
                    "direction": "head",
                    "delta_frames": 17,
                    "snap_mode": "grid",
                    "extend_prompt": "Wind blows coat before hero turns",
                },
            )
            self.assertEqual(extended["revision"], 2)
            self.assertEqual(extended["extend_plan"]["mode"], "head_precursor")
            self.assertEqual(extended["extend_plan"]["generated_new_frames"], 17)
            self.assertEqual(extended["timeline"]["boxes"][0]["frames"], 90)
            self.assertEqual(extended["timeline"]["boxes"][0]["generative_extend"]["mode"], "head_precursor")

            # Stale revision rejected with 409 revision_conflict
            with self.assertRaises(contracts.APIError) as stale_err:
                api.extend_clip(
                    created["id"],
                    {"expected_revision": 1, "box_id": "b1", "direction": "tail", "delta_frames": 17},
                )
            self.assertEqual(stale_err.exception.status, 409)

    def test_head_extend_shifts_nested_patch_coords_and_switch_cuts_and_passes_service_save(self):
        import tempfile
        from h3_continuity import patches as patch_mod
        from h3_continuity.timeline_api.records import Records

        with tempfile.TemporaryDirectory() as tmp:
            rec = Records(tmp)
            fake_profile = {"id": "p_default", "sha256": "0" * 64}

            def _prepare(prof, seq, body, resolved):
                # Run full timeline & patch validation just like real project save
                timeline.parse(json.dumps(body["timeline"]))
                for box in body["timeline"].get("boxes") or ():
                    patch_mod.parse_patches(box)
                return {
                    "name": seq,
                    "timeline": copy.deepcopy(body["timeline"]),
                    "settings": copy.deepcopy(body.get("settings") or {"context_frames": 22}),
                    "boxes": [],
                    "fingerprint": "f" * 64,
                }

            fake_profiles = SimpleNamespace(
                list=lambda: [fake_profile],
                get=lambda pid, sha=None: fake_profile,
                prepare=_prepare,
            )
            fake_assets = SimpleNamespace(resolve=lambda assets, tl, prof: [])
            api = service.TimelineAPI(rec, fake_profiles, fake_assets)

            created = api.create_project(
                {
                    "name": "Nested Coords Head Extend",
                    "profile": "p_default",
                    "settings": {"context_frames": 22, "carry_audio": True},
                    "timeline": {
                        "version": 1,
                        "requires": ["clip-edits-1", "video-layers-1"],
                        "bible": {
                            "entities": [
                                {
                                    "id": "e1",
                                    "name": "Hero",
                                    "kind": "character",
                                    "description": "Protagonist",
                                    "pictures": [],
                                    "looks": [],
                                    "pins": [
                                        {"box": "b1", "frame": 15},
                                        {"box": "b2", "frame": 8},
                                    ],
                                }
                            ]
                        },
                        "boxes": [
                            {
                                "id": "b1",
                                "frames": 56,
                                "seed": 42,
                                "cut": True,
                                "prompt": "Hero stands on rooftop",
                                "layers": [
                                    {
                                        "id": "b1_alt",
                                        "prompt": "Close-up rooftop",
                                        "previews": [
                                            {"frame": 0, "target": {"kind": "first"}},
                                            {"frame": 22, "target": {"kind": "shot", "shot": 2}},
                                        ],
                                    }
                                ],
                                "switch": {
                                    "fade": 0,
                                    "sound": "screen",
                                    "cuts": [
                                        {"at": 20, "to": "b1_alt"},
                                        {"at": 40, "to": "b1"},
                                    ],
                                },
                                "patches": [
                                    {
                                        "id": "p_kf",
                                        "kind": "keyframe_chunk",
                                        "in_frame": 10,
                                        "out_frame": 35,
                                        "snapped_start": 10,
                                        "snapped_end": 35,
                                        "guide_frame": 12,
                                        "keyframe_guides": [
                                            {"frame": 12, "image": {"type": "output", "subfolder": "h3_previews", "filename": "kf1.png"}},
                                            {"frame": 24, "image": {"type": "output", "subfolder": "h3_previews", "filename": "kf2.png"}},
                                        ],
                                        "spatial_mask": {
                                            "file": {"type": "output", "subfolder": "h3_masks", "filename": "mask.png"},
                                            "feather": 8,
                                            "keyframes": [
                                                {"frame": 10, "tx": 0.0, "ty": 0.0, "sx": 1.0, "sy": 1.0, "rot_deg": 0.0},
                                                {"frame": 30, "tx": 0.1, "ty": -0.05, "sx": 1.1, "sy": 1.1, "rot_deg": 5.0},
                                            ],
                                        },
                                        "visual_boxes": [
                                            {
                                                "id": 1,
                                                "intent": "change",
                                                "note": "Jacket collar",
                                                "keyframes": [
                                                    {"frame": 12, "bbox": [0.2, 0.2, 0.3, 0.3], "visible": True},
                                                    {"frame": 28, "bbox": [0.25, 0.2, 0.3, 0.3], "visible": True},
                                                ],
                                            }
                                        ],
                                    }
                                ],
                            },
                            {
                                "id": "b2",
                                "frames": 56,
                                "seed": 43,
                                "cut": True,
                                "prompt": "Reverse angle",
                                "layers": [
                                    {
                                        "id": "b2_alt",
                                        "prompt": "Wide angle",
                                        "memory": "selected",
                                        "memories": [
                                            {"box": "b1", "frame": 18},
                                        ],
                                    }
                                ],
                                "switch": {"fade": 0, "sound": "screen", "cuts": [{"at": 20, "to": "b2_alt"}]},
                            },
                        ],
                    },
                },
                "idem_nested_1",
            )

            extended = api.extend_clip(
                created["id"],
                {
                    "expected_revision": 1,
                    "box_id": "b1",
                    "direction": "head",
                    "delta_frames": 17,
                    "snap_mode": "grid",
                },
            )
            self.assertEqual(extended["revision"], 2)
            b1 = extended["timeline"]["boxes"][0]
            b2 = extended["timeline"]["boxes"][1]
            self.assertEqual(b1["frames"], 73)
            self.assertEqual(b1["generative_extend"]["head_frame_shift"], 17)
            p = b1["patches"][0]
            self.assertEqual((p["in_frame"], p["out_frame"], p["guide_frame"]), (27, 52, 29))
            self.assertEqual([g["frame"] for g in p["keyframe_guides"]], [29, 41])
            self.assertEqual([k["frame"] for k in p["spatial_mask"]["keyframes"]], [27, 47])
            self.assertEqual([k["frame"] for k in p["visual_boxes"][0]["keyframes"]], [29, 45])
            self.assertEqual(b1["switch"]["cuts"], [{"at": 37, "to": "b1_alt"}, {"at": 57, "to": "b1"}])
            # Layer previews (first preserved, non-first shifted), layer memories, and bible pins
            self.assertEqual([pr["frame"] for pr in b1["layers"][0]["previews"]], [0, 39])
            self.assertEqual(b2["layers"][0]["memories"], [{"box": "b1", "frame": 35}])
            self.assertEqual(
                extended["timeline"]["bible"]["entities"][0]["pins"],
                [{"box": "b1", "frame": 32}, {"box": "b2", "frame": 8}],
            )
            # Re-validate via parse_patches directly
            parsed_patches = patch_mod.parse_patches(b1, rendered_frames=b1["frames"])
            self.assertEqual([g["frame"] for g in parsed_patches[0]["keyframe_guides"]], [29, 41])

    def test_retimed_speed_and_reverse_visible_duration_ripple_and_overlap_checks(self):
        # 56f at speed=2.0 -> 28 visible frames; +17 raw frames -> 73f -> 37 visible frames (delta = +9)
        doc_fast = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "markers": [
                    {"id": "m_before", "frame": 10, "label": "Inside b1"},
                    {"id": "m_boundary", "frame": 28, "label": "Cut to b2"},
                ],
                "boxes": [
                    {"id": "b1", "track": "v1", "start": 0, "frames": 56, "speed": 2.0, "cut": True, "prompt": "Fast"},
                    {"id": "b2", "track": "v1", "start": 28, "frames": 56, "cut": True, "prompt": "Next"},
                ],
            },
        }
        # ripple=False rejects overlap against b2 starting at frame 28
        with self.assertRaises(contracts.APIError) as err:
            operations.extend_clip(copy.deepcopy(doc_fast), box_id="b1", direction="tail", delta_frames=17, ripple=False)
        self.assertEqual(err.exception.code, "invalid_arguments")

        # ripple=True shifts b2 (start=28) and m_boundary (28) by +9 -> 37 while raw spec keeps 17
        plan_fast = operations.extend_clip(doc_fast, box_id="b1", direction="tail", delta_frames=17, ripple=True)
        self.assertEqual(plan_fast.generated_new_frames, 17)
        self.assertEqual(plan_fast.effective_added_frames, 17)
        self.assertEqual(plan_fast.visible_frames_before, 28)
        self.assertEqual(plan_fast.visible_frames_after, 37)
        by_id = {b["id"]: b for b in doc_fast["timeline"]["boxes"]}
        self.assertEqual(by_id["b1"]["frames"], 73)
        self.assertEqual(by_id["b1"]["generative_extend"]["generated_new_frames"], 17)
        self.assertEqual(by_id["b1"]["generative_extend"]["effective_added_frames"], 17)
        self.assertEqual(by_id["b1"]["generative_extend"]["previous_rendered_frames"], 56)
        self.assertEqual(by_id["b2"]["start"], 37)
        self.assertEqual([m["frame"] for m in doc_fast["timeline"]["markers"]], [10, 37])
        parsed_fast = timeline.parse(json.dumps(doc_fast["timeline"]))
        self.assertEqual(timeline.visible_frames(parsed_fast, 0), 37)

        # speed=0.5: 56f -> 112 visible frames; +17 raw frames -> 73f -> 146 visible frames (delta = +34)
        doc_slow = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "markers": [{"id": "m_at_end", "frame": 112, "label": "End"}],
                "boxes": [
                    {"id": "s1", "track": "v1", "start": 0, "frames": 56, "speed": 0.5, "cut": True, "prompt": "Slow"},
                    {"id": "s2", "track": "v1", "start": 112, "frames": 56, "cut": True, "prompt": "After slow"},
                ],
            },
        }
        plan_slow = operations.extend_clip(doc_slow, box_id="s1", direction="tail", delta_frames=17, ripple=True)
        self.assertEqual(plan_slow.visible_frames_before, 112)
        self.assertEqual(plan_slow.visible_frames_after, 146)
        by_id_slow = {b["id"]: b for b in doc_slow["timeline"]["boxes"]}
        self.assertEqual(by_id_slow["s2"]["start"], 146)
        self.assertEqual(doc_slow["timeline"]["markers"][0]["frame"], 146)

        # reverse=True with speed=2.0: head extend with ripple=False rolls start leftward by retimed delta (9)
        doc_rev = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [
                    {"id": "r0", "track": "v1", "start": 0, "frames": 56, "speed": 2.0, "cut": True, "prompt": "Lead"},
                    {"id": "r1", "track": "v1", "start": 37, "frames": 56, "speed": 2.0, "reverse": True, "cut": True, "prompt": "Rev"},
                ],
            },
        }
        # r0 ends at 28; r1 starts at 37 (9f gap); head extend by 17 raw frames adds 9 visible frames -> start becomes 28!
        plan_rev = operations.extend_clip(doc_rev, box_id="r1", direction="head", delta_frames=17, ripple=False)
        self.assertEqual(plan_rev.visible_frames_before, 28)
        self.assertEqual(plan_rev.visible_frames_after, 37)
        by_id_rev = {b["id"]: b for b in doc_rev["timeline"]["boxes"]}
        self.assertEqual(by_id_rev["r1"]["start"], 28)
        self.assertEqual(by_id_rev["r1"]["frames"], 73)
        self.assertEqual(by_id_rev["r1"]["generative_extend"]["head_frame_shift"], 17)
        # Another head extend with ripple=False now overlaps r0 (ending at 28)
        with self.assertRaises(contracts.APIError) as rev_err:
            operations.extend_clip(copy.deepcopy(doc_rev), box_id="r1", direction="head", delta_frames=17, ripple=False)
        self.assertEqual(rev_err.exception.code, "invalid_arguments")

    def test_retimed_edge_cases_handle_reveal_exact_snap_freeze_and_gap_overlap(self):
        # (a) Retimed handle_reveal including fractional rounding (delta_frames=1 at speed=4.0 -> 0 visible delta)
        doc_reveal = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "markers": [{"id": "m_cut", "frame": 10, "label": "Cut"}],
                "boxes": [
                    {"id": "b1", "track": "v1", "start": 0, "frames": 56, "trim_out": 40, "speed": 4.0, "cut": True, "prompt": "Fast"},
                    {"id": "b2", "track": "v1", "start": 10, "frames": 56, "cut": True, "prompt": "Next"},
                ],
            },
        }
        plan_r1 = operations.extend_clip(doc_reveal, box_id="b1", direction="tail", delta_frames=1, ripple=True)
        self.assertEqual(plan_r1.mode, "handle_reveal")
        self.assertEqual(plan_r1.visible_frames_before, 10)
        self.assertEqual(plan_r1.visible_frames_after, 10)
        self.assertEqual(doc_reveal["timeline"]["boxes"][0]["trim_out"], 41)
        self.assertEqual(doc_reveal["timeline"]["boxes"][1]["start"], 10)
        self.assertEqual(doc_reveal["timeline"]["markers"][0]["frame"], 10)

        # Revealing 1 more frame (41 -> 42 at speed=4.0 -> floor(10.5+0.5)=11) shifts downstream by +1
        plan_r2 = operations.extend_clip(doc_reveal, box_id="b1", direction="tail", delta_frames=1, ripple=True)
        self.assertEqual(plan_r2.visible_frames_before, 10)
        self.assertEqual(plan_r2.visible_frames_after, 11)
        self.assertEqual(doc_reveal["timeline"]["boxes"][0]["trim_out"], 42)
        self.assertEqual(doc_reveal["timeline"]["boxes"][1]["start"], 11)
        self.assertEqual(doc_reveal["timeline"]["markers"][0]["frame"], 11)

        # (b) Retimed snap_mode="exact" on trimmed clip (both tail and head)
        doc_exact_tail = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [
                    {"id": "e1", "track": "v1", "start": 0, "frames": 56, "trim_in": 4, "trim_out": 48, "speed": 2.0, "cut": True, "prompt": "Trimmed"},
                    {"id": "e2", "track": "v1", "start": 22, "frames": 56, "cut": True, "prompt": "After"},
                ],
            },
        }
        plan_et = operations.extend_clip(doc_exact_tail, box_id="e1", direction="tail", delta_frames=12, snap_mode="exact", ripple=True)
        self.assertEqual(plan_et.effective_added_frames, 12)
        self.assertEqual(plan_et.visible_frames_before, 22)
        self.assertEqual(plan_et.visible_frames_after, 28)
        self.assertEqual(doc_exact_tail["timeline"]["boxes"][0]["frames"], 73)
        self.assertEqual(doc_exact_tail["timeline"]["boxes"][0]["trim_out"], 60)
        self.assertEqual(doc_exact_tail["timeline"]["boxes"][1]["start"], 28)

        doc_exact_head = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [
                    {"id": "eh1", "track": "v1", "start": 0, "frames": 56, "trim_in": 4, "trim_out": 50, "speed": 2.0, "cut": True, "prompt": "Trimmed head"},
                    {"id": "eh2", "track": "v1", "start": 23, "frames": 56, "cut": True, "prompt": "After"},
                ],
            },
        }
        plan_eh = operations.extend_clip(doc_exact_head, box_id="eh1", direction="head", delta_frames=10, snap_mode="exact", ripple=True)
        self.assertEqual(plan_eh.effective_added_frames, 10)
        self.assertEqual(plan_eh.visible_frames_before, 23)
        self.assertEqual(plan_eh.visible_frames_after, 28)
        self.assertEqual(doc_exact_head["timeline"]["boxes"][0]["trim_in"], 11)
        self.assertEqual(doc_exact_head["timeline"]["boxes"][0]["trim_out"], 67)
        self.assertEqual(doc_exact_head["timeline"]["boxes"][1]["start"], 28)

        # (c) Freeze clip with stale speed during handle_reveal ignores speed
        doc_freeze = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [
                    {"id": "fz1", "track": "v1", "start": 0, "frames": 48, "freeze": {"frames": 48}, "trim_out": 30, "speed": 2.0, "cut": True, "prompt": "Frozen"},
                    {"id": "fz2", "track": "v1", "start": 30, "frames": 56, "cut": True, "prompt": "After freeze"},
                ],
            },
        }
        plan_fz = operations.extend_clip(doc_freeze, box_id="fz1", direction="tail", delta_frames=10, ripple=True)
        self.assertEqual(plan_fz.mode, "handle_reveal")
        self.assertEqual(plan_fz.visible_frames_before, 30)
        self.assertEqual(plan_fz.visible_frames_after, 40)
        self.assertEqual(doc_freeze["timeline"]["boxes"][0]["trim_out"], 40)
        self.assertEqual(doc_freeze["timeline"]["boxes"][1]["start"], 40)

        # (d) speed=0.5 with ripple=False against a 20f gap (>17 raw delta_frames, <34 retimed added)
        doc_gap = {
            "settings": {"context_frames": 22},
            "timeline": {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [
                    {"id": "g1", "track": "v1", "start": 0, "frames": 56, "speed": 0.5, "cut": True, "prompt": "Slow"},
                    {"id": "g2", "track": "v1", "start": 132, "frames": 56, "cut": True, "prompt": "Gap 20f"},
                ],
            },
        }
        with self.assertRaises(contracts.APIError) as gap_err:
            operations.extend_clip(copy.deepcopy(doc_gap), box_id="g1", direction="tail", delta_frames=17, ripple=False)
        self.assertEqual(gap_err.exception.code, "invalid_arguments")

        # Exact 34f gap (start=146) succeeds with ripple=False
        doc_gap["timeline"]["boxes"][1]["start"] = 146
        plan_gap_ok = operations.extend_clip(doc_gap, box_id="g1", direction="tail", delta_frames=17, ripple=False)
        self.assertEqual(plan_gap_ok.visible_frames_before, 112)
        self.assertEqual(plan_gap_ok.visible_frames_after, 146)
        self.assertEqual(doc_gap["timeline"]["boxes"][1]["start"], 146)

    def test_clip_edits_retiming_and_shift_boundary_inputs(self):
        from h3_continuity import clip_edits

        # box_speed boundary inputs
        self.assertEqual(clip_edits.box_speed(None), 1.0)
        self.assertEqual(clip_edits.box_speed("not-a-dict"), 1.0)
        self.assertEqual(clip_edits.box_speed({"speed": 2.0, "freeze": {"frames": 24}}), 1.0)
        for bad in (None, True, False, "2.0", float("nan"), float("inf"), float("-inf"), 0.0, -1.0, 0.24, 4.01):
            self.assertEqual(clip_edits.box_speed({"speed": bad}), 1.0)
        self.assertEqual(clip_edits.box_speed({"speed": 0.25}), 0.25)
        self.assertEqual(clip_edits.box_speed({"speed": 4.0}), 4.0)

        # box_retimed_frames boundary inputs
        self.assertEqual(clip_edits.box_retimed_frames(0, {"speed": 2.0}), 0)
        self.assertEqual(clip_edits.box_retimed_frames(-5, {"speed": 0.5}), 0)
        self.assertEqual(clip_edits.box_retimed_frames(20, {"speed": 2.0, "freeze": {"frames": 20}}), 20)
        self.assertEqual(clip_edits.box_retimed_frames(1, {"speed": 4.0}), 1)
        self.assertEqual(clip_edits.box_retimed_frames(3, {"speed": 2.0}), 2)

        # shift_head_coordinates boundary inputs (no-ops and malformed entries)
        box = {
            "id": "b1",
            "patches": [None, {"in_frame": 5, "out_frame": True, "keyframe_guides": [None, {"frame": 6}, {"frame": 6.5}]}],
            "switch": {"cuts": [None, {"at": 10}, {"at": False}]},
            "previews": [{"frame": 0, "shot": 1}, {"frame": 12, "shot": 2}],
        }
        snap = copy.deepcopy(box)
        for bad_shift in (0, -17, True, 17.0, None):
            clip_edits.shift_head_coordinates({}, box, bad_shift)
        self.assertEqual(box, snap)
        clip_edits.shift_head_coordinates(None, None, 17)
        clip_edits.shift_head_coordinates(None, box, 17)
        self.assertEqual(box["patches"][1]["in_frame"], 22)
        self.assertIs(box["patches"][1]["out_frame"], True)
        self.assertEqual(box["patches"][1]["keyframe_guides"][1]["frame"], 23)
        self.assertEqual(box["patches"][1]["keyframe_guides"][2]["frame"], 6.5)
        self.assertEqual(box["switch"]["cuts"][1]["at"], 27)
        self.assertIs(box["switch"]["cuts"][2]["at"], False)
        self.assertEqual([p["frame"] for p in box["previews"]], [0, 29])

    def test_http_route_clip_extend_mounted_and_wired_to_service(self):
        import asyncio
        import json as _json
        from h3_continuity.timeline_api import routes as api_routes

        registered = {}

        class _FakeRouteTable:
            def _reg(self, method, path):
                def _dec(fn):
                    registered[(method, path)] = fn
                    return fn
                return _dec

            def get(self, path):
                return self._reg("GET", path)

            def post(self, path):
                return self._reg("POST", path)

            def put(self, path):
                return self._reg("PUT", path)

        calls = []

        class _FakeAPI:
            def extend_clip(self, project_id, body):
                calls.append((project_id, body))
                return {"id": project_id, "revision": 2, "extend_plan": {"mode": "tail_continuation", "direction": "tail"}}

        inst = SimpleNamespace(routes=_FakeRouteTable())
        api_routes.register(inst, _FakeAPI())
        key = ("POST", "/h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend")
        self.assertIn(key, registered)
        handler = registered[key]

        class _Req:
            def __init__(self, match_info, payload):
                self.match_info = match_info
                self._payload = payload

            async def json(self):
                return self._payload

        resp = asyncio.run(
            handler(_Req({"project_id": "proj_1", "clip_id": "b2"}, {"expected_revision": 1, "direction": "tail", "delta_frames": 17}))
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual(calls[0][0], "proj_1")
        self.assertEqual(calls[0][1]["box_id"], "b2")
        self.assertEqual(calls[0][1]["direction"], "tail")

        # Mismatched body box_id vs path clip_id returns 400
        bad_resp = asyncio.run(
            handler(_Req({"project_id": "proj_1", "clip_id": "b2"}, {"expected_revision": 1, "box_id": "other", "direction": "tail", "delta_frames": 17}))
        )
        self.assertEqual(bad_resp.status, 400)

    def test_timeline_batch_plan_and_save_segment_head_and_tail_stitch_and_fallback(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        from tests.continuity_support import enable_comfy_cpu
        enable_comfy_cpu()
        import torch
        from comfy.nested_tensor import NestedTensor
        from h3_continuity import batch_plan, conditioning, nodes, store, timeline as rules, timeline_node, timing

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "gen_ext_e2e"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            w, h = 64, 64
            lw, lh = w // 16, h // 16

            # Build base 73-frame (22-token) saved take for clip b1
            torch.manual_seed(777)
            base_frames = 73
            base_tok = timing.tokens_for_frames(base_frames)
            base_ticks = timing.ticks_for_frames(base_frames)
            base_v = torch.randn(1, 24, base_tok, lh, lw, dtype=torch.float32)
            base_a = torch.randn(1, 32, 2, base_ticks, dtype=torch.float32)

            doc_base = {
                "name": seq_name,
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "prompt": "",
                    "boxes": [
                        {
                            "id": "b1",
                            "frames": base_frames,
                            "prompt": "Hero stands on rooftop",
                            "seed": 42,
                            "cut": True,
                            "patches": [{"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 27}],
                        }
                    ],
                },
            }
            parsed_base = rules.parse(_json.dumps(doc_base["timeline"]))
            base_layout = rules.layout_key(parsed_base, 0, 39)
            base_settings = rules.box_settings(True, "t2va", w, h, 39, True, "match")
            entry1 = {
                "index": 1,
                "stem": store.stem(1),
                "frames": base_frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": w,
                "latent_height": h,
                "video": None,
                "audio_sample_rate": None,
                "description": "Hero stands on rooftop",
                "created": "2026-12-30T00:00:00",
                "timeline": {"box": "b1", "layout": base_layout, "mode": "t2va", "settings": base_settings},
            }
            store.save_segment(folder, entry1, base_v, base_a, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                ev = torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32)
                ea = torch.zeros(1, 32, 2, tks, dtype=torch.float32)
                return ([["cond", {}]], {"samples": NestedTensor((ev, ea))})

            # 1. Head precursor extend (+17f) with prior latent on disk -> stitches bit-exact (carryErr == 0.0)
            doc_head = copy.deepcopy(doc_base)
            plan_h = ge.apply_extend_clip(
                doc_head,
                box_id="b1",
                direction="head",
                delta_frames=17,
                snap_mode="grid",
                extend_prompt="Wind whips coat before hero turns",
                seed=555,
            )
            self.assertTrue(plan_h.needs_generation)
            self.assertEqual(doc_head["timeline"]["boxes"][0]["frames"], 90)
            self.assertEqual(doc_head["timeline"]["boxes"][0]["patches"][0]["in_frame"], 27)  # shifted +17
            tl_head_json = _json.dumps(doc_head["timeline"])
            parsed_head = rules.parse(tl_head_json)

            bp_head = batch_plan.inspect(folder, parsed_head, doc_head["settings"])
            self.assertEqual(bp_head["box_meta"]["b1"]["status"], "outdated")
            self.assertEqual(bp_head["box_meta"]["b1"]["generative_extend"]["direction"], "head")
            self.assertTrue(bp_head["box_meta"]["b1"]["generative_extend"]["has_prior_latent"])

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_head_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_head, seg_head, seed_head = out_tl[2], out_tl[3], out_tl[4]
                self.assertEqual(seed_head, 555)
                self.assertEqual(seg_head.frames, 39 + 17)
                self.assertIsNotNone(seg_head.ending_video)
                self.assertEqual(seg_head.timeline["generative_extend_stitch"]["direction"], "head")

                # Simulate sampling: keep suffix anchor exact, fill precursor with fresh tokens
                sv, sa = lat_head["samples"].tensors
                sampled_v = sv.clone()
                sampled_v[:, :, :5] = 0.25
                sampled_lat = {"samples": NestedTensor((sampled_v, sa.clone()))}
                nodes.H3C_SaveSegment.execute(seg_head, sampled_lat, 24.0, False, 16)

            man_after_head = store.load_manifest(folder)
            e1_head = next(e for e in man_after_head["segments"] if e["index"] == 1)
            self.assertEqual(e1_head["frames"], 90)
            stitched_v, _ = store.load_segment_latents(folder, e1_head)
            self.assertEqual(int(stitched_v.shape[2]), timing.tokens_for_frames(90))
            # Original 22 base tokens preserved bit-for-bit after 5 prepended precursor tokens!
            self.assertEqual(float((stitched_v[:, :, 5:] - base_v).abs().max().item()), 0.0)
            self.assertEqual(e1_head["timeline"]["generative_extend_applied"]["direction"], "head")
            bp_after_head = batch_plan.inspect(folder, parsed_head, doc_head["settings"])
            self.assertEqual(bp_after_head["box_meta"]["b1"]["status"], "done")

            # 2. Tail extend (+17f) on top of the 90f stitched clip -> stitches bit-exact to 107f!
            doc_tail = copy.deepcopy(doc_head)
            doc_tail["timeline"]["boxes"][0].pop("generative_extend", None)
            plan_t = ge.apply_extend_clip(
                doc_tail,
                box_id="b1",
                direction="tail",
                delta_frames=17,
                snap_mode="grid",
                extend_prompt="Hero leaps across rooftops",
            )
            self.assertTrue(plan_t.needs_generation)
            self.assertEqual(doc_tail["timeline"]["boxes"][0]["frames"], 107)
            tl_tail_json = _json.dumps(doc_tail["timeline"])
            parsed_tail = rules.parse(tl_tail_json)
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_t = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_tail_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_tail, seg_tail = out_t[2], out_t[3]
                self.assertEqual(seg_tail.frames, 39 + 17)
                self.assertIsNotNone(seg_tail.carried_video)
                sv_t, sa_t = lat_tail["samples"].tensors
                sampled_vt = sv_t.clone()
                sampled_vt[:, :, 12:] = -0.35
                nodes.H3C_SaveSegment.execute(seg_tail, {"samples": NestedTensor((sampled_vt, sa_t.clone()))}, 24.0, False, 16)

            man_after_tail = store.load_manifest(folder)
            e1_tail = next(e for e in man_after_tail["segments"] if e["index"] == 1)
            self.assertEqual(e1_tail["frames"], 107)
            stitched_vt, _ = store.load_segment_latents(folder, e1_tail)
            self.assertEqual(float((stitched_vt[:, :, : int(stitched_v.shape[2])] - stitched_v).abs().max().item()), 0.0)
            self.assertEqual(batch_plan.inspect(folder, parsed_tail, doc_tail["settings"])["box_meta"]["b1"]["status"], "done")

            # 3. Safe fallback when NO prior latent exists on disk: full 90f render preserving shifted coordinates!
            fallback_name = "gen_ext_fallback"
            fallback_dir = os.path.join(tmp, fallback_name)
            os.makedirs(fallback_dir, exist_ok=True)
            bp_fb = batch_plan.inspect(fallback_dir, parsed_head, doc_head["settings"])
            self.assertFalse(bp_fb["box_meta"]["b1"]["generative_extend"]["has_prior_latent"])
            self.assertTrue(bp_fb["box_meta"]["b1"]["generative_extend"]["fallback_full_render"])
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_fb = timeline_node.H3C_Timeline.execute(
                    name=fallback_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_head_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                seg_fb = out_fb[3]
                self.assertEqual(seg_fb.frames, 90)
                self.assertNotIn("generative_extend_stitch", seg_fb.timeline)
                self.assertIn("generative_extend_done", seg_fb.timeline)
                # Shifted patch coordinates remain intact at [27, 44]
                self.assertEqual(parsed_head.patches[0][0]["in_frame"], 27)
                self.assertEqual(parsed_head.patches[0][0]["out_frame"], 44)

    def test_save_segment_head_and_tail_extend_stitches_video_audio_guides_and_memory(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        import av
        from comfy.nested_tensor import NestedTensor
        from h3_continuity import batch_plan, conditioning, media, nodes, store, timeline as rules, timeline_node, timing

        def _solid_frames(count: int, h: int, w: int, rgb: tuple[float, float, float]) -> torch.Tensor:
            base = torch.tensor(rgb, dtype=torch.float32).view(1, 1, 1, 3).expand(count, h, w, 3).clone()
            # Subtle per-frame luma ramp so exit_motion is non-zero and frames are distinguishable
            ramp = torch.linspace(0.0, 0.08, count, dtype=torch.float32).view(count, 1, 1, 1)
            return (base + ramp).clamp(0.0, 1.0)

        def _sine_wave(frames: int, sr: int, freq: float) -> torch.Tensor:
            n = timing.sample_at_frame(frames, sr)
            t = torch.arange(n, dtype=torch.float32) / float(sr)
            wave = 0.25 * torch.sin(2.0 * 3.14159265 * freq * t)
            return wave.unsqueeze(0).repeat(2, 1)

        def _decode_mp4_frames_and_audio_seconds(path: str):
            with av.open(path) as container:
                v_frames = [f.to_ndarray(format="rgb24") for f in container.decode(video=0)]
            a_samples = 0
            a_sr = None
            with av.open(path) as container:
                if container.streams.audio:
                    a_sr = container.streams.audio[0].codec_context.rate
                    for af in container.decode(audio=0):
                        a_samples += af.samples
            return v_frames, (a_samples / float(a_sr) if a_sr else 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "gen_ext_media_stitch"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            w, h = 128, 96
            lw, lh = w // 16, h // 16
            sr = 32000

            doc_base = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 73, "cut": True, "prompt": "Hero stands on rooftop"},
                    ],
                },
            }
            parsed_base = rules.parse(_json.dumps(doc_base["timeline"]))
            base_frames = 73
            _, base_v, base_a = _make_av_latent(base_frames, h=lh, w=lw, seed=21)
            base_layout = rules.layout_key(parsed_base, 0, 39)
            base_settings = rules.box_settings(True, "t2va", w, h, 39, True, "match")

            # Real prior take media (blue-tinted frames + 440 Hz audio + guides + _mem.zip)
            blue_frames = _solid_frames(base_frames, h, w, (0.10, 0.25, 0.85))
            base_wave = _sine_wave(base_frames, sr, 440.0)
            entry1 = {
                "index": 1,
                "stem": store.stem(1),
                "frames": base_frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": w,
                "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": base_frames, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": sr,
                "description": "Hero stands on rooftop",
                "created": "2026-12-30T00:00:00",
                "timeline": {"box": "b1", "layout": base_layout, "mode": "t2va", "settings": base_settings},
            }
            media.write_segment_video(os.path.join(folder, entry1["video"]["file"]), blue_frames, 24.0, 16, (base_wave, sr))
            store.save_first_frame(folder, entry1, blue_frames[0])
            store.save_last_frame(folder, entry1, blue_frames[-1])
            store.save_first_guide_frame(folder, entry1, blue_frames[0])
            store.save_guide_frame(folder, entry1, blue_frames[-1])
            store.save_memory_frames(folder, entry1, blue_frames)
            store.save_segment(folder, entry1, base_v, base_a, base_wave)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                ev = torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32)
                ea = torch.zeros(1, 32, 2, tks, dtype=torch.float32)
                return ([["cond", {}]], {"samples": NestedTensor((ev, ea))})

            # 1. Head extend (+17f -> 90f) with real images, audio, and guide_frames
            doc_head = copy.deepcopy(doc_base)
            ge.apply_extend_clip(doc_head, box_id="b1", direction="head", delta_frames=17, snap_mode="grid", seed=101)
            tl_head_json = _json.dumps(doc_head["timeline"])
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_head_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_head, seg_head = out_tl[2], out_tl[3]
                ge_meta = seg_head.timeline["generative_extend_stitch"]
                self.assertEqual(ge_meta["base_audio_sample_rate"], sr)
                self.assertEqual(ge_meta["base_video_file"], entry1["video"]["file"])

                sv, sa = lat_head["samples"].tensors
                sampled_v = sv.clone()
                sampled_v[:, :, :5] = 0.25
                red_pre = _solid_frames(17, h, w, (0.85, 0.15, 0.10))
                ext_head_imgs = torch.cat([red_pre, blue_frames[:39]], dim=0)
                ext_head_audio = {"waveform": _sine_wave(56, sr, 220.0).unsqueeze(0), "sample_rate": sr}
                save_out = nodes.H3C_SaveSegment.execute(
                    seg_head, {"samples": NestedTensor((sampled_v, sa.clone()))}, 24.0, False, 16,
                    images=ext_head_imgs, audio=ext_head_audio, guide_frames=ext_head_imgs,
                ).args[0]

            self.assertNotIn("repeated the last frame", save_out)
            self.assertNotIn("dropped the extra frames", save_out)
            man_h = store.load_manifest(folder)
            e_head = next(e for e in man_h["segments"] if e["index"] == 1)
            self.assertEqual(e_head["frames"], 90)
            self.assertEqual(e_head["video"]["frames"], 90)

            h_frames, h_audio_sec = _decode_mp4_frames_and_audio_seconds(os.path.join(folder, e_head["video"]["file"]))
            self.assertEqual(len(h_frames), 90)
            self.assertAlmostEqual(h_audio_sec, 90.0 / 24.0, delta=0.12)
            # Frame 0 is red precursor; frame 40 (well after seam) is original blue prior frame
            self.assertGreater(float(h_frames[0][..., 0].mean()), float(h_frames[0][..., 2].mean()) + 100.0)
            self.assertGreater(float(h_frames[40][..., 2].mean()), float(h_frames[40][..., 0].mean()) + 100.0)

            w_head = store.load_waveform(folder, e_head)
            self.assertIsNotNone(w_head)
            self.assertEqual(w_head.shape, (2, timing.sample_at_frame(90, sr)))

            first_png = store.load_first_frame(folder, e_head)
            last_png = store.load_last_frame(folder, e_head)
            first_guide = store.load_first_guide_frame(folder, e_head)
            last_guide = store.load_continuation_frame(folder, e_head)
            self.assertIsNotNone(first_png)
            self.assertIsNotNone(last_png)
            self.assertIsNotNone(first_guide)
            self.assertIsNotNone(last_guide)
            self.assertGreater(float(first_png[..., 0].mean()), float(first_png[..., 2].mean()) + 0.4)
            self.assertGreater(float(first_guide[..., 0].mean()), float(first_guide[..., 2].mean()) + 0.4)
            self.assertGreater(float(last_png[..., 2].mean()), float(last_png[..., 0].mean()) + 0.4)
            self.assertGreater(float(last_guide[..., 2].mean()), float(last_guide[..., 0].mean()) + 0.4)
            self.assertIn("exit_motion", e_head)

            head_mem_picks = sorted(set(range(0, 90, 17)) | set(range(0, 90, 12)) | {89})
            head_mem = store.load_memory_frames(folder, e_head, head_mem_picks)
            self.assertIsNotNone(head_mem)
            self.assertEqual(tuple(head_mem.shape), (len(head_mem_picks), h, w, 3))
            self.assertGreater(float(head_mem[0, ..., 0].mean()), float(head_mem[0, ..., 2].mean()) + 0.4)
            self.assertGreater(float(head_mem[-1, ..., 2].mean()), float(head_mem[-1, ..., 0].mean()) + 0.4)

            # 2. Tail extend (+17f -> 107f) on top of the 90f stitched clip
            doc_tail = copy.deepcopy(doc_head)
            doc_tail["timeline"]["boxes"][0].pop("generative_extend", None)
            ge.apply_extend_clip(doc_tail, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid", seed=202)
            tl_tail_json = _json.dumps(doc_tail["timeline"])
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_t = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_tail_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_tail, seg_tail = out_t[2], out_t[3]
                sv_t, sa_t = lat_tail["samples"].tensors
                sampled_vt = sv_t.clone()
                sampled_vt[:, :, 12:] = -0.35
                green_tail = _solid_frames(17, h, w, (0.10, 0.85, 0.15))
                ext_tail_imgs = torch.cat([blue_frames[-39:], green_tail], dim=0)
                ext_tail_audio = {"waveform": _sine_wave(56, sr, 660.0).unsqueeze(0), "sample_rate": sr}
                save_out_t = nodes.H3C_SaveSegment.execute(
                    seg_tail, {"samples": NestedTensor((sampled_vt, sa_t.clone()))}, 24.0, False, 16,
                    images=ext_tail_imgs, audio=ext_tail_audio, guide_frames=ext_tail_imgs,
                ).args[0]

            self.assertNotIn("repeated the last frame", save_out_t)
            man_t = store.load_manifest(folder)
            e_tail = next(e for e in man_t["segments"] if e["index"] == 1)
            self.assertEqual(e_tail["frames"], 107)
            self.assertEqual(e_tail["video"]["frames"], 107)

            t_frames, t_audio_sec = _decode_mp4_frames_and_audio_seconds(os.path.join(folder, e_tail["video"]["file"]))
            self.assertEqual(len(t_frames), 107)
            self.assertAlmostEqual(t_audio_sec, 107.0 / 24.0, delta=0.12)
            # Red head (0), blue middle (50), green tail (106)
            self.assertGreater(float(t_frames[0][..., 0].mean()), float(t_frames[0][..., 2].mean()) + 100.0)
            self.assertGreater(float(t_frames[50][..., 2].mean()), float(t_frames[50][..., 1].mean()) + 100.0)
            self.assertGreater(float(t_frames[106][..., 1].mean()), float(t_frames[106][..., 0].mean()) + 100.0)

            w_tail = store.load_waveform(folder, e_tail)
            self.assertIsNotNone(w_tail)
            self.assertEqual(w_tail.shape, (2, timing.sample_at_frame(107, sr)))

            t_first_guide = store.load_first_guide_frame(folder, e_tail)
            t_last_guide = store.load_continuation_frame(folder, e_tail)
            self.assertIsNotNone(t_first_guide)
            self.assertIsNotNone(t_last_guide)
            self.assertGreater(float(t_first_guide[..., 0].mean()), float(t_first_guide[..., 2].mean()) + 0.4)
            self.assertGreater(float(t_last_guide[..., 1].mean()), float(t_last_guide[..., 0].mean()) + 0.4)

            tail_mem_picks = sorted(set(range(0, 107, 17)) | set(range(0, 107, 12)) | {106})
            tail_mem = store.load_memory_frames(folder, e_tail, tail_mem_picks)
            self.assertIsNotNone(tail_mem)
            self.assertEqual(tuple(tail_mem.shape), (len(tail_mem_picks), h, w, 3))
            self.assertGreater(float(tail_mem[0, ..., 0].mean()), float(tail_mem[0, ..., 2].mean()) + 0.4)
            self.assertGreater(float(tail_mem[-1, ..., 1].mean()), float(tail_mem[-1, ..., 0].mean()) + 0.4)
            self.assertEqual(
                batch_plan.inspect(folder, rules.parse(tl_tail_json), doc_tail["settings"])["box_meta"]["b1"]["status"],
                "done",
            )

    def test_save_segment_continuing_clip_tail_extend_preserves_overlap_and_media(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        import av
        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, media, nodes, store, timeline as rules, timeline_node, timing

        def _solid_frames(count: int, h: int, w: int, rgb: tuple[float, float, float]) -> torch.Tensor:
            return torch.tensor(rgb, dtype=torch.float32).view(1, 1, 1, 3).expand(count, h, w, 3).clone()

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "gen_ext_cont_overlap"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            w, h = 128, 96
            lw, lh = w // 16, h // 16
            sr = 32000

            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 73, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "cut": False, "prompt": "Clip 2 continues"},
                    ],
                },
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=31)
            _, v2, a2 = _make_av_latent(39 + 68, h=lh, w=lw, seed=32)

            b1_frames = _solid_frames(73, h, w, (0.2, 0.2, 0.2))
            b1_wave = torch.zeros((2, timing.sample_at_frame(73, sr)), dtype=torch.float32)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 73, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": sr, "description": "Clip 1", "created": "2026-12-30T00:00:00",
                "timeline": {
                    "box": "b1",
                    "layout": rules.layout_key(parsed, 0, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                },
            }
            media.write_segment_video(os.path.join(folder, entry1["video"]["file"]), b1_frames, 24.0, 16, (b1_wave, sr))
            store.save_guide_frame(folder, entry1, b1_frames[-1])
            store.save_segment(folder, entry1, v1, a1, b1_wave)

            # Continuing clip b2: 39 carried + 68 played = 107 total; distinctive magenta _overlap.mp4!
            b2_played = _solid_frames(68, h, w, (0.10, 0.30, 0.85))
            b2_full_24 = torch.cat([_solid_frames(39, h, w, (0.2, 0.2, 0.2)), b2_played], dim=0)
            b2_overlap_imgs = _solid_frames(4, h, w, (0.90, 0.10, 0.90))
            b2_wave = torch.full((2, timing.sample_at_frame(107, sr)), 0.1, dtype=torch.float32)
            overlap_file = store.stem(2) + store.OVERLAP_SUFFIX
            overlap_path = os.path.join(folder, overlap_file)
            media.write_segment_video(overlap_path, b2_overlap_imgs, 24.0, 10, None)
            with open(overlap_path, "rb") as f:
                original_overlap_bytes = f.read()

            overlap_meta = {"file": overlap_file, "frames": 4, "fps": 24.0, "color_space": "sRGB", "codec": "H.264"}
            entry2 = {
                "index": 2, "stem": store.stem(2), "frames": 107, "context_frames": 39, "carried_audio": True,
                "carried_from": entry1["created"], "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(2) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 68, "color_space": "sRGB", "codec": "H.264", "overlap": overlap_meta},
                "audio_sample_rate": sr, "description": "Clip 2 continues", "created": "2026-12-30T00:00:01",
                "timeline": {
                    "box": "b2",
                    "layout": rules.layout_key(parsed, 1, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(False, "t2va", w, h, 39, True, "match"),
                },
            }
            media.write_segment_video(
                os.path.join(folder, entry2["video"]["file"]), b2_played, 24.0, 16,
                (b2_wave[:, timing.sample_at_frame(39, sr):], sr),
            )
            store.save_first_frame(folder, entry2, b2_played[0])
            store.save_last_frame(folder, entry2, b2_played[-1])
            store.save_guide_frame(folder, entry2, b2_played[-1])
            store.save_memory_frames(folder, entry2, b2_full_24)
            store.save_segment(folder, entry2, v2, a2, b2_wave)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1, entry2], "takes": []})

            # Tail extend continuing clip b2 by +17f -> played=85, total=124, context=39
            doc_ext = copy.deepcopy(doc)
            ge.apply_extend_clip(doc_ext, box_id="b2", direction="tail", delta_frames=17, snap_mode="grid", seed=303)
            tl_ext_json = _json.dumps(doc_ext["timeline"])

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                ev = torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32)
                ea = torch.zeros(1, 32, 2, tks, dtype=torch.float32)
                return ([["cond", {}]], {"samples": NestedTensor((ev, ea))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_ext_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_ext, seg_ext = out_tl[2], out_tl[3]
                ge_meta = seg_ext.timeline["generative_extend_stitch"]
                self.assertEqual(ge_meta["base_audio_sample_rate"], sr)
                self.assertEqual(ge_meta["base_overlap"], overlap_meta)

                sv, sa = lat_ext["samples"].tensors
                sampled_v = sv.clone()
                sampled_v[:, :, 12:] = 0.4
                yellow_tail = _solid_frames(17, h, w, (0.90, 0.85, 0.10))
                ext_imgs = torch.cat([b2_played[-39:], yellow_tail], dim=0)
                ext_audio = {
                    "waveform": torch.full((1, 2, timing.sample_at_frame(56, sr)), 0.2, dtype=torch.float32),
                    "sample_rate": sr,
                }
                save_out = nodes.H3C_SaveSegment.execute(
                    seg_ext, {"samples": NestedTensor((sampled_v, sa.clone()))}, 24.0, False, 16,
                    images=ext_imgs, audio=ext_audio, guide_frames=ext_imgs,
                ).args[0]

            self.assertNotIn("repeated the last frame", save_out)
            man_after = store.load_manifest(folder)
            e2_after = next(e for e in man_after["segments"] if e["index"] == 2)
            self.assertEqual(e2_after["frames"], 124)
            self.assertEqual(e2_after["context_frames"], 39)
            self.assertEqual(e2_after["video"]["frames"], 85)

            # Verify MP4 has 85 frames: prior blue + new yellow
            mp4_path = os.path.join(folder, e2_after["video"]["file"])
            with av.open(mp4_path) as container:
                v_frames = [f.to_ndarray(format="rgb24") for f in container.decode(video=0)]
            with av.open(mp4_path) as container:
                a_sr = container.streams.audio[0].codec_context.rate
                a_samples = sum(af.samples for af in container.decode(audio=0))
            self.assertEqual(len(v_frames), 85)
            self.assertAlmostEqual(a_samples / float(a_sr), 85.0 / 24.0, delta=0.12)
            self.assertGreater(float(v_frames[0][..., 2].mean()), float(v_frames[0][..., 0].mean()) + 100.0)
            self.assertGreater(float(v_frames[84][..., 0].mean()), float(v_frames[84][..., 2].mean()) + 100.0)

            # Verify _overlap.mp4 bytes & metadata are preserved identically from prior take!
            new_overlap_meta = e2_after["video"].get("overlap")
            self.assertIsInstance(new_overlap_meta, dict)
            self.assertEqual(new_overlap_meta["frames"], 4)
            self.assertEqual(new_overlap_meta["fps"], 24.0)
            new_overlap_path = os.path.join(folder, new_overlap_meta["file"])
            self.assertTrue(os.path.isfile(new_overlap_path))
            with open(new_overlap_path, "rb") as f:
                self.assertEqual(f.read(), original_overlap_bytes)

            # Verify .safetensors waveform has full 124-frame length (39 carried + 85 played)
            w_after = store.load_waveform(folder, e2_after)
            self.assertIsNotNone(w_after)
            self.assertEqual(w_after.shape, (2, timing.sample_at_frame(124, sr)))

            # Verify _guide.png and _mem.zip cover full 124-frame range
            g_after = store.load_continuation_frame(folder, e2_after)
            self.assertIsNotNone(g_after)
            self.assertGreater(float(g_after[..., 0].mean()), float(g_after[..., 2].mean()) + 0.4)
            mem_picks = sorted(set(range(0, 124, 17)) | set(range(0, 124, 12)) | {123})
            mem_after = store.load_memory_frames(folder, e2_after, mem_picks)
            self.assertIsNotNone(mem_after)
            self.assertEqual(tuple(mem_after.shape), (len(mem_picks), h, w, 3))

    def test_save_segment_generative_extend_missing_prior_video_raises_and_cleans_up(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, store, timeline as rules, timeline_node, timing

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "gen_ext_missing_mp4"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            w, h = 128, 96
            lw, lh = w // 16, h // 16

            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {"version": 1, "boxes": [{"id": "b1", "frames": 73, "cut": True, "prompt": "Clip"}]},
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=41)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 73, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": 32000, "description": "Clip", "created": "2026-12-30T00:00:00",
                "timeline": {
                    "box": "b1",
                    "layout": rules.layout_key(parsed, 0, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                },
            }
            # Deliberately do NOT write segment_0001.mp4 on disk!
            store.save_segment(folder, entry1, v1, a1, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            doc_ext = copy.deepcopy(doc)
            ge.apply_extend_clip(doc_ext, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            tl_ext_json = _json.dumps(doc_ext["timeline"])

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                ev = torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32)
                ea = torch.zeros(1, 32, 2, tks, dtype=torch.float32)
                return ([["cond", {}]], {"samples": NestedTensor((ev, ea))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_ext_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_ext, seg_ext = out_tl[2], out_tl[3]
                ext_imgs = torch.zeros((56, h, w, 3), dtype=torch.float32)
                with self.assertRaisesRegex(ValueError, "missing on disk"):
                    nodes.H3C_SaveSegment.execute(seg_ext, lat_ext, 24.0, False, 16, images=ext_imgs)

            # Verify no orphaned temp files or new-stem files were left behind
            leftover = [f for f in os.listdir(folder) if ".tmp" in f or f.startswith("segment_0001_")]
            self.assertEqual(leftover, [])

    def test_save_segment_generative_extend_normalizes_finishing_mismatch(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        import av
        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, media, nodes, store, timeline as rules, timeline_node, timing

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "gen_ext_mismatch_norm"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            w, h = 128, 96
            lw, lh = w // 16, h // 16

            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {"version": 1, "boxes": [{"id": "b1", "frames": 73, "cut": True, "prompt": "Clip"}]},
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=51)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 73, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": None, "description": "Clip", "created": "2026-12-30T00:00:00",
                "timeline": {
                    "box": "b1",
                    "layout": rules.layout_key(parsed, 0, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                },
            }
            prior_imgs = torch.full((73, h, w, 3), 0.3, dtype=torch.float32)
            media.write_segment_video(os.path.join(folder, entry1["video"]["file"]), prior_imgs, 24.0, 16, None)
            store.save_segment(folder, entry1, v1, a1, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            doc_ext = copy.deepcopy(doc)
            ge.apply_extend_clip(doc_ext, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            tl_ext_json = _json.dumps(doc_ext["timeline"])

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                ev = torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32)
                ea = torch.zeros(1, 32, 2, tks, dtype=torch.float32)
                return ([["cond", {}]], {"samples": NestedTensor((ev, ea))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_ext_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_ext, seg_ext = out_tl[2], out_tl[3]
                # Extension pass finishes at 48 fps, 160x128 (different from prior 24 fps, 128x96)
                ext_imgs_48 = torch.full((timing.frames_at_fps(56, 48.0), 128, 160, 3), 0.35, dtype=torch.float32)
                save_out = nodes.H3C_SaveSegment.execute(
                    seg_ext, lat_ext, 48.0, False, 16, images=ext_imgs_48,
                ).args[0]

            self.assertIn("Normalized prior take video", save_out)
            self.assertNotIn("repeated the last frame", save_out)
            man = store.load_manifest(folder)
            e1 = next(e for e in man["segments"] if e["index"] == 1)
            self.assertEqual(e1["video"]["width"], 160)
            self.assertEqual(e1["video"]["height"], 128)
            self.assertEqual(e1["video"]["frames"], 180)
            with av.open(os.path.join(folder, e1["video"]["file"])) as container:
                v_frames = list(container.decode(video=0))
            self.assertEqual(len(v_frames), 180)
            self.assertEqual((v_frames[0].width, v_frames[0].height), (160, 128))

    def test_exact_length_prior_clip_falls_back_in_timeline_and_rejects_mismatch_in_save_segment(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, media, nodes, store, timeline as rules, timeline_node, timing

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_exact_prior"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            w, h = 128, 96
            lw, lh = w // 16, h // 16

            # Prior clip rendered off-grid with exact=True: frames=73, played=60 (MP4 has 60 frames)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {"version": 1, "boxes": [{"id": "b1", "frames": 60, "cut": True, "prompt": "Exact clip"}]},
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=61)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "played": 60, "context_frames": 0,
                "carried_audio": False, "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 60, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": 32000, "description": "Exact clip", "created": "2026-12-30T00:00:00",
                "timeline": {
                    "box": "b1",
                    "layout": rules.layout_key(parsed, 0, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                },
            }
            prior_imgs = torch.full((60, h, w, 3), 0.3, dtype=torch.float32)
            media.write_segment_video(os.path.join(folder, entry1["video"]["file"]), prior_imgs, 24.0, 16, None)
            store.save_segment(folder, entry1, v1, a1, torch.zeros((2, timing.sample_at_frame(73, 32000))))
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            doc_ext = copy.deepcopy(doc)
            ge.apply_extend_clip(doc_ext, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            tl_ext_json = _json.dumps(doc_ext["timeline"])

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                ev = torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32)
                ea = torch.zeros(1, 32, 2, tks, dtype=torch.float32)
                return ([["cond", {}]], {"samples": NestedTensor((ev, ea))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_ext_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                seg_ext = out_tl[3]
                notes_text = "\n".join(x for x in out_tl if isinstance(x, str))

            # Timeline must fall back to full-clip render instead of stitching an exact=True prior clip.
            self.assertNotIn("generative_extend_stitch", seg_ext.timeline or {})
            self.assertIn("fallback", notes_text.lower())

            # Defensive check in _write_ge_stitched_video: mismatched prior MP4 frame count (60 vs 73) raises.
            ext_imgs = torch.full((56, h, w, 3), 0.5, dtype=torch.float32)
            fake_entry = {"stem": "0001_v2", "frames": 90, "context_frames": 0}
            fake_ge = {
                "direction": "tail",
                "anchor_context_frames": 39,
                "added_frames": 17,
                "base_frames": 73,
                "base_stem": entry1["stem"],
                "base_video_file": entry1["video"]["file"],
            }
            with self.assertRaisesRegex(ValueError, "decoded to 60 frames"):
                nodes._write_ge_stitched_video(
                    folder, fake_entry, ext_imgs, 24.0, 16, None, None, [], fake_ge,
                )

    def test_stitch_extended_video_frames_rife_2n_minus_1_and_non_integer_fps_rounding(self):
        import os
        import tempfile

        from h3_continuity import media, timing

        with tempfile.TemporaryDirectory() as tmp:
            w, h = 64, 64

            # Case 1: 48 fps 2x RIFE (k=2) with normal 48fps prior (78f) and RIFE ext (2*56 - 1 = 111f -> ext_new=33 < 34)
            prior_48 = os.path.join(tmp, "prior_48.mp4")
            media.write_segment_video(prior_48, torch.full((78, h, w, 3), 0.25, dtype=torch.float32), 48.0, 16, None)
            ext_rife = torch.full((111, h, w, 3), 0.6, dtype=torch.float32)
            notes_rife = []
            stitched_rife, prior_cnt = media.stitch_extended_video_frames(
                prior_48, ext_rife,
                direction="tail", fps=48.0, anchor_context_frames=39, generated_new_frames=17,
                base_played=39, notes=notes_rife,
            )
            self.assertEqual(prior_cnt, 78)
            self.assertEqual(stitched_rife.shape[0], timing.frames_at_fps(56, 48.0))  # 112
            self.assertTrue(any("repeated the last frame" in n for n in notes_rife))

            # Case 2: 48 fps 2x RIFE with BOTH prior (2*39 - 1 = 77f) and ext (2*56 - 1 = 111f) RIFE-short
            prior_48_rife = os.path.join(tmp, "prior_48_rife.mp4")
            media.write_segment_video(prior_48_rife, torch.full((77, h, w, 3), 0.25, dtype=torch.float32), 48.0, 16, None)
            stitched_both, prior_cnt_both = media.stitch_extended_video_frames(
                prior_48_rife, ext_rife,
                direction="tail", fps=48.0, anchor_context_frames=39, generated_new_frames=17,
                base_played=39, notes=[],
            )
            self.assertEqual(prior_cnt_both, 77)
            self.assertEqual(stitched_both.shape[0], timing.frames_at_fps(56, 48.0))  # 112

            # Case 3: 25 fps rounding where frames_at_fps(39, 25)=41 + frames_at_fps(17, 25)=18 = 59 > frames_at_fps(56, 25)=58
            prior_25 = os.path.join(tmp, "prior_25.mp4")
            media.write_segment_video(prior_25, torch.full((41, h, w, 3), 0.25, dtype=torch.float32), 25.0, 16, None)
            ext_25 = torch.full((58, h, w, 3), 0.6, dtype=torch.float32)
            stitched_25_tail, _ = media.stitch_extended_video_frames(
                prior_25, ext_25,
                direction="tail", fps=25.0, anchor_context_frames=39, generated_new_frames=17,
                base_played=39, notes=[],
            )
            self.assertEqual(stitched_25_tail.shape[0], 58)
            stitched_25_head, _ = media.stitch_extended_video_frames(
                prior_25, ext_25,
                direction="head", fps=25.0, anchor_context_frames=39, generated_new_frames=17,
                base_played=39, notes=[],
            )
            self.assertEqual(stitched_25_head.shape[0], 58)

            # Case 4: 30 fps rounding (base=22 -> 28f, new=17 -> 21f, total=39 -> 49f; 1-frame short ext=48f)
            prior_30 = os.path.join(tmp, "prior_30.mp4")
            media.write_segment_video(prior_30, torch.full((28, h, w, 3), 0.25, dtype=torch.float32), 30.0, 16, None)
            ext_30_short = torch.full((48, h, w, 3), 0.6, dtype=torch.float32)
            stitched_30, _ = media.stitch_extended_video_frames(
                prior_30, ext_30_short,
                direction="tail", fps=30.0, anchor_context_frames=22, generated_new_frames=17,
                base_played=22, notes=[],
            )
            self.assertEqual(stitched_30.shape[0], timing.frames_at_fps(39, 30.0))  # 49

    def test_stitch_extended_waveform_40hz_tick_grid_alignment_and_short_ext(self):
        import math

        from h3_continuity import media, timing

        sr = 32000
        total_frames = 90
        total_samples = timing.sample_at_frame(total_frames, sr)
        t = torch.arange(total_samples, dtype=torch.float32) / sr
        tone = torch.sin(2.0 * math.pi * 440.0 * t).unsqueeze(0).repeat(2, 1)

        # Tail extend: 73f + 17f = 90f, anchor = 39f ((73 - 39) % 3 = 1 != 0)
        # H3 copies tail audio starting at audio_tail_start(73, 122, 39) = 57 ticks = 45600 samples.
        base_n = timing.sample_at_frame(73, sr)
        tail_tick = timing.audio_tail_start(73, timing.ticks_for_frames(73), 39)
        tail_start_sample = round(tail_tick * sr / timing.AUDIO_TICKS_PER_SECOND)
        base_w = tone[:, :base_n].clone()
        ext_w = tone[:, tail_start_sample:tail_start_sample + timing.sample_at_frame(56, sr)].clone()
        stitched_tail, out_sr = media.stitch_extended_waveform(
            base_w, sr, ext_w, sr,
            direction="tail", base_frames=73, anchor_context_frames=39, stitched_frames=90,
        )
        self.assertEqual(out_sr, sr)
        self.assertEqual(stitched_tail.shape, (2, total_samples))
        # Continuous 440 Hz sine must survive the seam with zero phase flanging / comb-filtering.
        seam_diff_tail = float((stitched_tail[:, base_n - 1024:base_n + 1024] - tone[:, base_n - 1024:base_n + 1024]).abs().max())
        self.assertLess(seam_diff_tail, 1e-4)

        # Head extend: 17f + 73f = 90f, anchor = 39f ((56 - 39) % 3 = 2 != 0)
        # H3 places base audio tick 0 at audio_tail_start(56, 93, 39) = 28 ticks = 22400 samples in ext_w.
        head_tick = timing.audio_tail_start(56, timing.ticks_for_frames(56), 39)
        head_anchor_sample = round(head_tick * sr / timing.AUDIO_TICKS_PER_SECOND)
        ext_head_w = tone[:, :timing.sample_at_frame(56, sr)].clone()
        base_head_w = tone[:, head_anchor_sample:head_anchor_sample + base_n].clone()
        stitched_head, out_sr_h = media.stitch_extended_waveform(
            base_head_w, sr, ext_head_w, sr,
            direction="head", base_frames=73, anchor_context_frames=39, stitched_frames=90,
        )
        self.assertEqual(out_sr_h, sr)
        self.assertEqual(stitched_head.shape, (2, total_samples))
        seam_diff_head = float(
            (stitched_head[:, head_anchor_sample - 512:head_anchor_sample + 1024]
             - tone[:, head_anchor_sample - 512:head_anchor_sample + 1024]).abs().max()
        )
        self.assertLess(seam_diff_head, 1e-4)

        # Short ext_w (ext_w.shape[1] < ext_local for tail, and < ext_anchor_sample for head) must not crash.
        short_ext = torch.full((2, 1000), 0.25, dtype=torch.float32)
        out_short_tail, _ = media.stitch_extended_waveform(
            base_w, sr, short_ext, sr,
            direction="tail", base_frames=73, anchor_context_frames=39, stitched_frames=90,
        )
        self.assertEqual(out_short_tail.shape, (2, total_samples))
        out_short_head, _ = media.stitch_extended_waveform(
            base_head_w, sr, short_ext, sr,
            direction="head", base_frames=73, anchor_context_frames=39, stitched_frames=90,
        )
        self.assertEqual(out_short_head.shape, (2, total_samples))

    def test_ge_guides_head_played_high_fps_and_overlap_probe_fallback(self):
        import os
        import tempfile

        from h3_continuity import media, nodes, store, timing

        with tempfile.TemporaryDirectory() as tmp:
            w, h = 64, 64
            base_stem = store.stem(1)
            base_stub = {"stem": base_stem}
            # Prior guide frame (final frame of prior clip) is pure blue.
            store.save_guide_frame(tmp, base_stub, torch.tensor([[[0.0, 0.0, 1.0]]]).expand(h, w, 3))
            # Stitched 48 fps video for head extend (17 + 73 = 90f -> 180 frames at 48 fps).
            # Played = 60f (ext_run_frames=56 <= end_idx=60 < total_frames=90).
            # At 48 fps, played index is frames_at_fps(60, 48.0) - 1 = 119 (mark pure green),
            # while raw 24 fps index 59 is pure red.
            stitched_48 = torch.full((180, h, w, 3), 0.2, dtype=torch.float32)
            stitched_48[59] = torch.tensor([1.0, 0.0, 0.0])
            stitched_48[119] = torch.tensor([0.0, 1.0, 0.0])
            guide_ext = torch.full((56, h, w, 3), 0.4, dtype=torch.float32)
            entry = {"stem": "0001_v2", "frames": 90, "played": 60, "context_frames": 0}
            ge_stitch = {
                "direction": "head",
                "base_stem": base_stem,
                "base_frames": 73,
                "base_context_frames": 0,
                "added_frames": 17,
                "ext_run_frames": 56,
            }
            nodes._save_ge_stitched_guides_and_memory(
                tmp, entry, guide_ext, stitched_48, None, 48.0, w, h, "sRGB", [], ge_stitch,
            )
            saved_guide = store.load_continuation_frame(tmp, entry)
            self.assertIsNotNone(saved_guide)
            # Must match frame 119 (green), NOT raw 24fps index 59 (red) or prior final guide (blue).
            self.assertGreater(float(saved_guide[..., 1].mean()), 0.85)
            self.assertLess(float(saved_guide[..., 0].mean()), 0.15)
            self.assertLess(float(saved_guide[..., 2].mean()), 0.15)

            # Overlap probe fallback when base_overlap metadata is absent on a continuing clip
            prior_mp4 = os.path.join(tmp, f"{base_stem}.mp4")
            prior_ov = os.path.join(tmp, base_stem + store.OVERLAP_SUFFIX)
            media.write_segment_video(prior_mp4, torch.full((34, h, w, 3), 0.3, dtype=torch.float32), 24.0, 16, None)
            media.write_segment_video(prior_ov, torch.full((6, h, w, 3), 0.5, dtype=torch.float32), 24.0, 10, None)
            entry_cont = {"stem": "0002_v2", "frames": 90, "context_frames": 39}
            ext_imgs = torch.full((56, h, w, 3), 0.3, dtype=torch.float32)
            ge_cont = {
                "direction": "tail",
                "anchor_context_frames": 39,
                "added_frames": 17,
                "base_frames": 73,
                "base_stem": base_stem,
                "base_video_file": f"{base_stem}.mp4",
                "base_overlap": None,
            }
            nodes._write_ge_stitched_video(
                tmp, entry_cont, ext_imgs, 24.0, 16, None, None, [], ge_cont,
            )
            ov_rec = entry_cont["video"].get("overlap")
            self.assertIsNotNone(ov_rec)
            self.assertEqual(ov_rec["frames"], 6)
            self.assertAlmostEqual(ov_rec["fps"], 24.0, places=2)

    def test_stitch_extended_waveform_base_frames_mod3_eq_2_no_silence_and_crossfade(self):
        import math

        from h3_continuity import media, timing

        sr = 32000
        base_frames = 56  # 56 % 3 == 2: ticks_for_frames(56) = 93 -> 74400 < sample_at_frame(56, 32000) = 74667
        anchor_frames = 39
        stitched_frames = 73
        base_len = round(timing.ticks_for_frames(base_frames) * sr / timing.AUDIO_TICKS_PER_SECOND)
        seam_nominal = timing.sample_at_frame(base_frames, sr)
        self.assertLess(base_len, seam_nominal)

        total_samples = timing.sample_at_frame(stitched_frames, sr)
        tail_tick = timing.audio_tail_start(base_frames, timing.ticks_for_frames(base_frames), anchor_frames)
        tail_start_sample = round(tail_tick * sr / timing.AUDIO_TICKS_PER_SECOND)

        # 1. Continuous 440 Hz sine wave must have no 8.33 ms silence dropout or phase jump at the seam.
        t = torch.arange(total_samples + 4096, dtype=torch.float32) / sr
        tone = torch.sin(2.0 * math.pi * 440.0 * t).unsqueeze(0).repeat(2, 1)
        base_w = tone[:, :base_len].clone()
        ext_len = round(timing.ticks_for_frames(anchor_frames + (stitched_frames - base_frames)) * sr / timing.AUDIO_TICKS_PER_SECOND)
        ext_w = tone[:, tail_start_sample:tail_start_sample + ext_len].clone()

        stitched, out_sr = media.stitch_extended_waveform(
            base_w, sr, ext_w, sr,
            direction="tail",
            base_frames=base_frames,
            anchor_context_frames=anchor_frames,
            stitched_frames=stitched_frames,
        )
        self.assertEqual(out_sr, sr)
        self.assertEqual(stitched.shape, (2, total_samples))
        seam_diff = float((stitched[:, base_len - 1024:base_len + 1024] - tone[:, base_len - 1024:base_len + 1024]).abs().max())
        self.assertLess(seam_diff, 1e-4)

        # 2. Distinct DC levels verify both zero-gap elimination AND that the raised-cosine crossfade actually ran.
        dc_base = torch.full((2, base_len), 1.0, dtype=torch.float32)
        dc_ext = torch.full((2, ext_len), 0.5, dtype=torch.float32)
        stitched_dc, _ = media.stitch_extended_waveform(
            dc_base, sr, dc_ext, sr,
            direction="tail",
            base_frames=base_frames,
            anchor_context_frames=anchor_frames,
            stitched_frames=stitched_frames,
        )
        # No hard-zero silence gap in [base_len : seam_nominal]
        gap_slice = stitched_dc[:, base_len:seam_nominal]
        self.assertGreater(float(gap_slice.min()), 0.49)
        self.assertLess(float(gap_slice.max()), 0.51)
        # Raised-cosine crossfade midpoint inside [base_len - xf : base_len) should be ~0.75 (not 1.0)
        xf = round(media.CROSSFADE_SECONDS * sr)
        mid_val = float(stitched_dc[0, base_len - xf // 2])
        self.assertGreater(mid_val, 0.65)
        self.assertLess(mid_val, 0.85)

    def test_hdr_pq_seam_blending_and_exposure_decay(self):
        import os
        import tempfile
        import numpy as np

        from h3_continuity import color, media

        # 1. Direct _blend_head_extend_seam in HDR PQ: verify exposure gain uses _apply_exposure_gain
        #    (sRGB-projected delta) rather than multiplying raw PQ code values.
        h, w = 16, 16
        # Prior head is slightly brighter than extension suffix in PQ space, with a highlight region.
        prior_sdr = torch.full((4, h, w, 3), 0.50, dtype=torch.float32)
        ext_sdr = torch.full((4, h, w, 3), 0.46, dtype=torch.float32)
        prior_pq = color.convert(prior_sdr, "sRGB", "HDR PQ").clamp(0.0, 1.0).numpy()
        ext_pq = color.convert(ext_sdr, "sRGB", "HDR PQ").clamp(0.0, 1.0).numpy()

        blended_pq, gain_pq, applied_pq = media._blend_head_extend_seam(
            [prior_pq[i] for i in range(4)], ext_pq, True, space="HDR PQ", color_mod=color,
        )
        self.assertTrue(applied_pq)
        self.assertGreater(gain_pq, 1.05)
        self.assertAlmostEqual(gain_pq, 0.50 / 0.46, places=2)
        # Expected frame 0 uses _apply_exposure_gain in "HDR PQ", not raw ext_pq * gain_pq
        expected_e_adj = media._apply_exposure_gain(ext_pq[0], gain_pq, "HDR PQ", color)
        raw_scaled = np.clip(ext_pq[0] * gain_pq, 0.0, 1.0)
        alpha0 = 1.0 / (4 + 1)
        expected_f0 = np.clip((1.0 - alpha0) * expected_e_adj + alpha0 * prior_pq[0], 0.0, 1.0)
        raw_f0 = np.clip((1.0 - alpha0) * raw_scaled + alpha0 * prior_pq[0], 0.0, 1.0)
        self.assertLess(float(np.abs(blended_pq[0] - expected_f0).max()), 1e-5)
        self.assertGreater(float(np.abs(blended_pq[0] - raw_f0).mean()), 1e-3)

        # 2. End-to-end stitch_extended_video_frames in HDR PQ (tail and head) exercises
        #    space-aware seam blending and _apply_exposure_gain decay loops cleanly.
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            prior_mp4 = os.path.join(tmp, "prior_sdr.mp4")
            media.write_segment_video(
                prior_mp4, torch.full((39, 32, 32, 3), 0.50, dtype=torch.float32), 24.0, 16, None, color_space="sRGB",
            )
            # Prior converts sRGB 0.50 -> HDR PQ (~0.427); ext is HDR PQ from sRGB 0.46 (~0.410).
            ext_clip = color.convert(torch.full((56, 32, 32, 3), 0.46, dtype=torch.float32), "sRGB", "HDR PQ")

            with (
                mock.patch.object(media, "_blend_continuation_seam", wraps=media._blend_continuation_seam) as m_tail_blend,
                mock.patch.object(media, "_apply_exposure_gain", wraps=media._apply_exposure_gain) as m_gain_tail,
            ):
                stitched_tail, prior_cnt_t = media.stitch_extended_video_frames(
                    prior_mp4, ext_clip,
                    direction="tail", fps=24.0, anchor_context_frames=39, generated_new_frames=17,
                    base_played=39, color_space="HDR PQ", notes=[],
                )
            self.assertEqual(prior_cnt_t, 39)
            self.assertEqual(stitched_tail.shape, (56, 32, 32, 3))
            self.assertEqual(m_tail_blend.call_args.kwargs.get("space"), "HDR PQ")
            self.assertIs(m_tail_blend.call_args.kwargs.get("color_mod"), color)
            # _apply_exposure_gain called both inside _blend_continuation_seam and in the tail decay loop
            self.assertGreater(m_gain_tail.call_count, 2)
            self.assertGreater(float(stitched_tail[39].mean()), float(ext_clip[39].mean()) + 1e-3)

            with (
                mock.patch.object(media, "_blend_head_extend_seam", wraps=media._blend_head_extend_seam) as m_head_blend,
                mock.patch.object(media, "_apply_exposure_gain", wraps=media._apply_exposure_gain) as m_gain_head,
            ):
                stitched_head, prior_cnt_h = media.stitch_extended_video_frames(
                    prior_mp4, ext_clip,
                    direction="head", fps=24.0, anchor_context_frames=39, generated_new_frames=17,
                    base_played=39, color_space="HDR PQ", notes=[],
                )
            self.assertEqual(prior_cnt_h, 39)
            self.assertEqual(stitched_head.shape, (56, 32, 32, 3))
            self.assertEqual(m_head_blend.call_args.kwargs.get("space"), "HDR PQ")
            self.assertIs(m_head_blend.call_args.kwargs.get("color_mod"), color)
            # _apply_exposure_gain called both inside _blend_head_extend_seam and in the head decay loop
            self.assertGreater(m_gain_head.call_count, 2)
            self.assertGreater(float(stitched_head[16].mean()), float(ext_clip[16].mean()) + 1e-3)

    def test_head_extend_fresh_bit_exact_zero_vae_and_continuing_clip_context_strip(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        import av
        from comfy.nested_tensor import NestedTensor
        from h3_continuity import (
            conditioning,
            latent_handover,
            media,
            nodes,
            store,
            timeline as rules,
            timeline_node,
            timing,
        )

        class _StubLinearH3VAE:
            def __init__(self, height: int, width: int):
                self.height = height
                self.width = width
                self.decode_calls = 0
                self.encode_calls = 0

            def decode(self, z: torch.Tensor) -> torch.Tensor:
                self.decode_calls += 1
                frames = []
                for idx in range(int(z.shape[2])):
                    span = timing.FRAME_PER_TOKEN[idx % 5]
                    val = z[0, :3, idx].mean(dim=(1, 2)).clamp(0.0, 1.0)
                    frames.append(val.view(1, 1, 1, 3).expand(span, self.height, self.width, 3).clone())
                return torch.cat(frames, dim=0)

            def encode(self, pixels: torch.Tensor) -> torch.Tensor:
                self.encode_calls += 1
                tokens = timing.tokens_for_frames(int(pixels.shape[0]))
                lh, lw = self.height // 16, self.width // 16
                out = torch.zeros((1, 24, tokens, lh, lw), dtype=torch.float32)
                cursor = 0
                for idx in range(tokens):
                    span = timing.FRAME_PER_TOKEN[idx % 5]
                    rgb = pixels[cursor:cursor + span].mean(dim=(0, 1, 2))
                    out[0, :3, idx] = rgb.view(3, 1, 1)
                    cursor += span
                return out

        def _solid_frames(count: int, h: int, w: int, rgb: tuple[float, float, float]) -> torch.Tensor:
            return torch.tensor(rgb, dtype=torch.float32).view(1, 1, 1, 3).expand(count, h, w, 3).clone()

        def _fake_encode(box_plan, *args, **kwargs):
            tok = timing.tokens_for_frames(box_plan.generated)
            tks = timing.ticks_for_frames(box_plan.generated)
            return ([["cond", {}]], {"samples": NestedTensor((
                torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32),
                torch.zeros(1, 32, 2, tks, dtype=torch.float32),
            ))})

        w, h = 128, 96
        lw, lh = w // 16, h // 16
        sr = 32000

        # ------------------------------------------------------------------
        # Case 1: prior_base_ctx == 0 (fresh clip) keeps zero-VAE bit-exact path
        # ------------------------------------------------------------------
        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_head_fresh_zero_vae"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {"version": 1, "boxes": [{"id": "b1", "frames": 73, "cut": True, "prompt": "Fresh clip"}]},
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=701)
            b1_imgs = _solid_frames(73, h, w, (0.10, 0.30, 0.85))
            b1_wave = torch.full((2, timing.sample_at_frame(73, sr)), 0.4, dtype=torch.float32)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 73, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": sr, "description": "Fresh clip", "created": "2026-12-30T00:00:00",
                "timeline": {
                    "box": "b1",
                    "layout": rules.layout_key(parsed, 0, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                },
            }
            media.write_segment_video(os.path.join(folder, entry1["video"]["file"]), b1_imgs, 24.0, 16, (b1_wave, sr))
            store.save_first_frame(folder, entry1, b1_imgs[0])
            store.save_last_frame(folder, entry1, b1_imgs[-1])
            store.save_guide_frame(folder, entry1, b1_imgs[-1])
            store.save_memory_frames(folder, entry1, b1_imgs)
            store.save_segment(folder, entry1, v1, a1, b1_wave)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            doc_ext = copy.deepcopy(doc)
            ge.apply_extend_clip(doc_ext, box_id="b1", direction="head", delta_frames=17, snap_mode="grid", seed=702)
            stub_vae = _StubLinearH3VAE(h, w)
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=_json.dumps(doc_ext["timeline"]),
                    clip=object(), vae=stub_vae, audio_vae=object(),
                ).args
                lat_ext, seg_ext = out_tl[2], out_tl[3]
                # Zero-VAE path: VAE decode/encode must NOT be called and ge_base_video is None
                self.assertEqual(stub_vae.decode_calls, 0)
                self.assertEqual(stub_vae.encode_calls, 0)
                self.assertIsNone(seg_ext.ge_base_video)
                self.assertEqual(seg_ext.timeline["generative_extend_stitch"]["base_strip_context_frames"], 0)
                # Suffix anchor matches v1 bit-for-bit
                self.assertTrue(torch.equal(seg_ext.ending_video, v1[:1, :, :12]))

                sv, sa = lat_ext["samples"].tensors
                sampled_v = sv.clone()
                sampled_v[:, :, :5] = 0.25
                sampled_a = sa.clone()
                sampled_a[..., :28] = 0.15
                ext_imgs = torch.cat([_solid_frames(17, h, w, (0.10, 0.85, 0.20)), b1_imgs[:39]], dim=0)
                ext_audio = {
                    "waveform": torch.cat([
                        torch.full((1, 2, timing.sample_at_frame(17, sr)), 0.15, dtype=torch.float32),
                        torch.full((1, 2, timing.sample_at_frame(39, sr)), 0.4, dtype=torch.float32),
                    ], dim=-1),
                    "sample_rate": sr,
                }
                nodes.H3C_SaveSegment.execute(
                    seg_ext, {"samples": NestedTensor((sampled_v, sampled_a))}, 24.0, False, 16,
                    images=ext_imgs, audio=ext_audio, guide_frames=ext_imgs,
                )

            man = store.load_manifest(folder)
            e1_after = next(e for e in man["segments"] if e["index"] == 1)
            self.assertEqual(e1_after["frames"], 90)
            self.assertEqual(e1_after["context_frames"], 0)
            self.assertIsNone(e1_after.get("played"))
            v_after, a_after = store.load_segment_latents(folder, e1_after)
            self.assertTrue(torch.equal(v_after[:, :, 5:], v1))
            self.assertEqual(int(a_after.shape[-1]), timing.ticks_for_frames(90))
            w_after = store.load_waveform(folder, e1_after)
            self.assertEqual(w_after.shape, (2, timing.sample_at_frame(90, sr)))
            with av.open(os.path.join(folder, e1_after["video"]["file"])) as container:
                self.assertEqual(len(list(container.decode(video=0))), 90)

        # ------------------------------------------------------------------
        # Case 2: prior_base_ctx > 0 (continuing clip flipped to cut=True)
        # ------------------------------------------------------------------
        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_head_cont_strip"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 73, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "cut": False, "prompt": "Clip 2 continues"},
                    ],
                },
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=711)
            # Construct v2 (107f = 32 tokens): carried context [0..11] is bright RED (0.9, 0.1, 0.1),
            # played region [12..31] is bright BLUE (0.1, 0.2, 0.85).
            v2 = torch.zeros((1, 24, timing.tokens_for_frames(107), lh, lw), dtype=torch.float32)
            v2[0, 0, :12] = 0.90
            v2[0, 1, :12] = 0.10
            v2[0, 2, :12] = 0.10
            v2[0, 0, 12:] = 0.10
            v2[0, 1, 12:] = 0.20
            v2[0, 2, 12:] = 0.85

            # Construct a2 (178 ticks): carried context [0..64] = -1.0, played [65..177] = ramp [1.0..2.0].
            strip_tick = timing.ticks_for_frames(39)  # 65
            total_ticks = timing.ticks_for_frames(107)  # 178
            played_ticks = total_ticks - strip_tick  # 113
            a2 = torch.full((1, 32, 2, total_ticks), -1.0, dtype=torch.float32)
            played_ramp = torch.linspace(1.0, 2.0, played_ticks, dtype=torch.float32).view(1, 1, 1, played_ticks)
            a2[..., strip_tick:] = played_ramp.expand(1, 32, 2, played_ticks)

            b1_imgs = _solid_frames(73, h, w, (0.90, 0.10, 0.10))
            b1_wave = torch.zeros((2, timing.sample_at_frame(73, sr)), dtype=torch.float32)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 73, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": sr, "description": "Clip 1", "created": "2026-12-30T00:00:00",
                "timeline": {
                    "box": "b1",
                    "layout": rules.layout_key(parsed, 0, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                },
            }
            media.write_segment_video(os.path.join(folder, entry1["video"]["file"]), b1_imgs, 24.0, 16, (b1_wave, sr))
            store.save_guide_frame(folder, entry1, b1_imgs[-1])
            store.save_segment(folder, entry1, v1, a1, b1_wave)

            b2_ctx_imgs = _solid_frames(39, h, w, (0.90, 0.10, 0.10))
            b2_played_imgs = _solid_frames(68, h, w, (0.10, 0.20, 0.85))
            b2_full_24 = torch.cat([b2_ctx_imgs, b2_played_imgs], dim=0)
            ctx_samples = timing.sample_at_frame(39, sr)
            played_samples = timing.sample_at_frame(107, sr) - ctx_samples
            b2_wave = torch.cat([
                torch.full((2, ctx_samples), -0.9, dtype=torch.float32),
                torch.full((2, played_samples), 0.5, dtype=torch.float32),
            ], dim=-1)
            overlap_file = store.stem(2) + store.OVERLAP_SUFFIX
            media.write_segment_video(os.path.join(folder, overlap_file), _solid_frames(4, h, w, (0.9, 0.1, 0.9)), 24.0, 10, None)
            overlap_meta = {"file": overlap_file, "frames": 4, "fps": 24.0, "color_space": "sRGB", "codec": "H.264"}
            entry2 = {
                "index": 2, "stem": store.stem(2), "frames": 107, "context_frames": 39, "carried_audio": True,
                "audio_pin": {"start_tick": 0, "ticks": 65},
                "carried_from": entry1["created"], "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(2) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 68, "color_space": "sRGB", "codec": "H.264", "overlap": overlap_meta},
                "audio_sample_rate": sr, "description": "Clip 2 continues", "created": "2026-12-30T00:00:01",
                "timeline": {
                    "box": "b2",
                    "layout": rules.layout_key(parsed, 1, 39),
                    "mode": "t2va",
                    "settings": rules.box_settings(False, "t2va", w, h, 39, True, "match"),
                },
            }
            media.write_segment_video(
                os.path.join(folder, entry2["video"]["file"]), b2_played_imgs, 24.0, 16,
                (b2_wave[:, ctx_samples:], sr),
            )
            store.save_first_frame(folder, entry2, b2_played_imgs[0])
            store.save_last_frame(folder, entry2, b2_played_imgs[-1])
            store.save_guide_frame(folder, entry2, b2_played_imgs[-1])
            store.save_memory_frames(folder, entry2, b2_full_24)
            store.save_segment(folder, entry2, v2, a2, b2_wave)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1, entry2], "takes": []})

            # 2a. User flips cut=True on a 17n continuing clip (68f) without trim_out/exact and runs
            # snap_mode="grid" (+17f -> box.frames=90, trim_end=90 > 85 available): must fall back to full render
            # rather than writing an 85f MP4 that breaks track_output._missing() or downstream tail carry.
            doc_grid_fb = copy.deepcopy(doc)
            doc_grid_fb["timeline"]["boxes"][1]["cut"] = True
            ge.apply_extend_clip(doc_grid_fb, box_id="b2", direction="head", delta_frames=17, snap_mode="grid", seed=712)
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_grid_fb = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=_json.dumps(doc_grid_fb["timeline"]),
                    clip=object(), vae=_StubLinearH3VAE(h, w), audio_vae=object(),
                ).args
                seg_grid_fb = out_grid_fb[3]
                notes_grid_fb = "\n".join(x for x in out_grid_fb if isinstance(x, str))
            self.assertNotIn("generative_extend_stitch", seg_grid_fb.timeline or {})
            self.assertIn("fallback", notes_grid_fb.lower())
            self.assertIn("90", notes_grid_fb)
            self.assertIn("85", notes_grid_fb)

            # 2b. With exact=True (or trim_out=68) preserving the 68f played span, apply_extend_clip sets
            # box.frames=90 and trim_out=85 (trim_end=85 == 17+68), so context-stripped head-extend stitches cleanly.
            doc_ext = copy.deepcopy(doc)
            doc_ext["timeline"]["boxes"][1]["cut"] = True
            doc_ext["timeline"]["boxes"][1]["exact"] = True
            ge.apply_extend_clip(doc_ext, box_id="b2", direction="head", delta_frames=17, snap_mode="grid", seed=712)
            self.assertEqual(doc_ext["timeline"]["boxes"][1]["frames"], 90)
            self.assertEqual(doc_ext["timeline"]["boxes"][1]["trim_out"], 85)
            stub_vae = _StubLinearH3VAE(h, w)

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
                mock.patch.object(
                    latent_handover, "offgrid_window_video", wraps=latent_handover.offgrid_window_video
                ) as m_offgrid,
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=_json.dumps(doc_ext["timeline"]),
                    clip=object(), vae=stub_vae, audio_vae=object(),
                ).args
                lat_ext, seg_ext = out_tl[2], out_tl[3]

                # offgrid_window_video must be called with warm_halo=True and bias_cancel=True
                m_offgrid.assert_called_once()
                self.assertIs(m_offgrid.call_args.kwargs.get("warm_halo"), True)
                self.assertIs(m_offgrid.call_args.kwargs.get("bias_cancel"), True)

                # Anchor must land on played BLUE frames (NOT carried RED context)
                self.assertGreater(float(seg_ext.ending_video[:, 2].mean()), float(seg_ext.ending_video[:, 0].mean()) + 0.5)
                # Ending audio must match played ramp starting at strip_tick=65 (NO -1.0 context audio)
                self.assertTrue(torch.allclose(seg_ext.ending_audio, a2[:1, ..., strip_tick:strip_tick + 65]))

                # Stripped base attached on SegmentPlan and ge_stitch_meta clean-fresh metadata
                self.assertIsNotNone(seg_ext.ge_base_video)
                self.assertEqual(timing.frames_for_tokens(int(seg_ext.ge_base_video.shape[2])), 73)
                ge_meta = seg_ext.timeline["generative_extend_stitch"]
                self.assertEqual(ge_meta["base_context_frames"], 0)
                self.assertEqual(ge_meta["base_strip_context_frames"], 39)
                self.assertEqual(ge_meta["base_frames"], 73)
                self.assertEqual(ge_meta["base_played"], 68)
                self.assertIs(ge_meta["base_carried_audio"], False)
                self.assertIsNone(ge_meta["base_audio_pin"])
                self.assertIsNone(ge_meta["base_carried_from"])
                self.assertIsNone(ge_meta["base_overlap"])
                self.assertEqual(seg_ext.timeline.get("played"), 85)

                # Simulate sampling green precursor (17f) + blue anchor (39f) = 56f
                sv, sa = lat_ext["samples"].tensors
                sampled_v = sv.clone()
                sampled_v[:, 0, :5] = 0.10
                sampled_v[:, 1, :5] = 0.85
                sampled_v[:, 2, :5] = 0.20
                sampled_a = sa.clone()
                sampled_a[..., :28] = 0.25
                precursor_imgs = _solid_frames(17, h, w, (0.10, 0.85, 0.20))
                ext_imgs = torch.cat([precursor_imgs, b2_played_imgs[:39]], dim=0)
                head_anchor_sample = round(timing.audio_tail_start(56, timing.ticks_for_frames(56), 39) * sr / 40)
                ext_wave = torch.full((1, 2, timing.sample_at_frame(56, sr)), 0.5, dtype=torch.float32)
                ext_wave[..., :head_anchor_sample] = 0.2
                ext_audio = {"waveform": ext_wave, "sample_rate": sr}

                nodes.H3C_SaveSegment.execute(
                    seg_ext, {"samples": NestedTensor((sampled_v, sampled_a))}, 24.0, False, 16,
                    images=ext_imgs, audio=ext_audio, guide_frames=ext_imgs,
                )

            man_after = store.load_manifest(folder)
            e2_after = next(e for e in man_after["segments"] if e["index"] == 2)
            # Clean fresh clip metadata
            self.assertEqual(e2_after["context_frames"], 0)
            self.assertEqual(e2_after["frames"], 90)
            self.assertEqual(e2_after["played"], 85)
            self.assertIs(e2_after["carried_audio"], False)
            self.assertNotIn("audio_pin", e2_after)
            self.assertNotIn("carried_from", e2_after)
            self.assertNotIn("overlap", e2_after["video"])
            self.assertFalse(os.path.exists(os.path.join(folder, e2_after["stem"] + store.OVERLAP_SUFFIX)))

            # Video & audio latents aligned: 90f (27 tokens), 150 ticks with zero shift
            v_after, a_after = store.load_segment_latents(folder, e2_after)
            self.assertEqual(timing.frames_for_tokens(int(v_after.shape[2])), 90)
            self.assertEqual(int(a_after.shape[-1]), timing.ticks_for_frames(90))
            # Precursor audio ticks [0..27] = 0.25, played base ticks [28..140] = played_ramp (no -1.0!)
            self.assertTrue(torch.allclose(a_after[..., :28], torch.full((1, 32, 2, 28), 0.25)))
            self.assertTrue(torch.allclose(a_after[..., 28:28 + played_ticks], a2[:1, ..., strip_tick:]))
            self.assertGreater(float(a_after.min()), 0.0)

            # Waveform: zero -0.9 context audio, precursor [0..head_anchor_sample] = +0.2, played = +0.5
            w_after = store.load_waveform(folder, e2_after)
            self.assertIsNotNone(w_after)
            self.assertEqual(w_after.shape, (2, timing.sample_at_frame(90, sr)))
            self.assertGreater(float(w_after.min()), -0.05)
            self.assertAlmostEqual(float(w_after[:, :head_anchor_sample - 100].mean()), 0.2, places=2)
            self.assertAlmostEqual(
                float(w_after[:, head_anchor_sample + 2000:head_anchor_sample + played_samples - 100].mean()),
                0.5,
                places=2,
            )

            # MP4: 85 frames (17 green precursor + 68 blue played) and ~85/24 s audio
            mp4_path = os.path.join(folder, e2_after["video"]["file"])
            with av.open(mp4_path) as container:
                v_frames = [f.to_ndarray(format="rgb24") for f in container.decode(video=0)]
            with av.open(mp4_path) as container:
                a_sr = container.streams.audio[0].codec_context.rate
                a_samples = sum(af.samples for af in container.decode(audio=0))
            self.assertEqual(len(v_frames), 85)
            self.assertAlmostEqual(a_samples / float(a_sr), 85.0 / 24.0, delta=0.12)
            # Frame 0 is green precursor, frame 25 is blue played (never red carried context!)
            self.assertGreater(float(v_frames[0][..., 1].mean()), float(v_frames[0][..., 0].mean()) + 100.0)
            self.assertGreater(float(v_frames[25][..., 2].mean()), float(v_frames[25][..., 0].mean()) + 100.0)

            # _mem.zip: indices 0..16 are green precursor, 17..84 are blue played (mapped past strip_ctx=39, never red!)
            mem_picks = sorted(set(range(0, 85, 17)) | set(range(0, 85, 12)) | {84})
            mem_after = store.load_memory_frames(folder, e2_after, mem_picks)
            self.assertIsNotNone(mem_after)
            self.assertEqual(tuple(mem_after.shape), (len(mem_picks), h, w, 3))
            idx_to_pos = {idx: pos for pos, idx in enumerate(mem_picks)}
            self.assertGreater(float(mem_after[idx_to_pos[0], ..., 1].mean()), float(mem_after[idx_to_pos[0], ..., 0].mean()) + 0.4)
            for played_mem_idx in (17, 34, 51, 68, 84):
                frame_t = mem_after[idx_to_pos[played_mem_idx]]
                self.assertGreater(float(frame_t[..., 2].mean()), float(frame_t[..., 0].mean()) + 0.4)

            # Guard in _resolve_tail_carry: even if a timeline requests trim_end=90 > played=85,
            # _resolve_tail_carry clamps to store.played_frames(base_entry)=85 so padded frames [85..89] are never carried.
            v_padded = v_after.clone()
            # Paint last 2 tokens (frames [85..89] reside in the final padded tail) bright RED (0.95, 0.05, 0.05)
            v_padded[:, 0, -1:] = 0.95
            v_padded[:, 1, -1:] = 0.05
            v_padded[:, 2, -1:] = 0.05
            store.save_segment(folder, e2_after, v_padded, a_after, w_after)
            doc_over = copy.deepcopy(doc_ext)
            doc_over["timeline"]["boxes"][1].pop("trim_out", None)
            parsed_over = rules.parse(_json.dumps(doc_over["timeline"]))
            tail_v, tail_a, tail_guide = timeline_node._resolve_tail_carry(
                folder, parsed_over, 1, e2_after, 39, True, stub_vae, None,
            )
            self.assertEqual(timing.frames_for_tokens(int(tail_v.shape[2])), 39)
            self.assertEqual(int(tail_a.shape[-1]), timing.ticks_for_frames(39))
            # Carried tail must remain BLUE (played [46..85)), never RED (padded [85..89])
            self.assertGreater(float(tail_v[:, 2, -1].mean()), float(tail_v[:, 0, -1].mean()) + 0.4)
            self.assertIsNotNone(tail_guide)

    def test_head_extend_context_strip_cal_vae_guide_and_missing_base_sr(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import (
            conditioning,
            latent_handover,
            learned_continuity,
            media,
            nodes,
            store,
            timeline as rules,
            timeline_node,
            timing,
        )

        class _StubCalBaseVAE:
            def __init__(self, height: int, width: int):
                self.height = height
                self.width = width

            def decode(self, z: torch.Tensor) -> torch.Tensor:
                n = timing.frames_for_tokens(int(z.shape[2]))
                return torch.full((n, self.height, self.width, 3), 0.5, dtype=torch.float32)

            def encode(self, pixels: torch.Tensor) -> torch.Tensor:
                tok = timing.tokens_for_frames(int(pixels.shape[0]))
                return torch.full((1, 24, tok, self.height // 16, self.width // 16), 0.5, dtype=torch.float32)

        class _IdentityCalibrator(torch.nn.Module):
            def forward(self, z: torch.Tensor, **kwargs) -> torch.Tensor:
                return z

        w, h = 128, 96
        lw, lh = w // 16, h // 16
        sr = 32000

        def _fake_encode(box_plan, *args, **kwargs):
            tok = timing.tokens_for_frames(box_plan.generated)
            tks = timing.ticks_for_frames(box_plan.generated)
            return ([["cond", {}]], {"samples": NestedTensor((
                torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32),
                torch.zeros(1, 32, 2, tks, dtype=torch.float32),
            ))})

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_head_cal_guide_sr"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 73, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 68, "cut": False, "prompt": "Clip 2"},
                    ],
                },
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=731)
            _, v2, a2 = _make_av_latent(107, h=lh, w=lw, seed=732)
            b1_imgs = torch.full((73, h, w, 3), 0.2, dtype=torch.float32)
            b2_played_imgs = torch.full((68, h, w, 3), 0.2, dtype=torch.float32)
            # Distinctive CYAN 24fps guide frame on prior take b2
            cyan_guide = torch.tensor((0.05, 0.90, 0.90), dtype=torch.float32).view(1, 1, 3).expand(h, w, 3).clone()
            ctx_samples = timing.sample_at_frame(39, sr)
            played_samples = timing.sample_at_frame(107, sr) - ctx_samples
            b2_wave = torch.cat([
                torch.full((2, ctx_samples), -0.9, dtype=torch.float32),
                torch.full((2, played_samples), 0.5, dtype=torch.float32),
            ], dim=-1)

            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(1) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 73, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": sr, "description": "Clip 1", "created": "2026-12-30T00:00:00",
                "timeline": {"box": "b1", "layout": rules.layout_key(parsed, 0, 39), "mode": "t2va",
                             "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match")},
            }
            # Deliberately set audio_sample_rate=None on prior entry2 to test strip_sr fallback to ext sample_rate
            entry2 = {
                "index": 2, "stem": store.stem(2), "frames": 107, "context_frames": 39, "carried_audio": True,
                "latent_width": w, "latent_height": h,
                "video": {"file": store.stem(2) + ".mp4", "fps": 24.0, "width": w, "height": h,
                          "frames": 68, "color_space": "sRGB", "codec": "H.264"},
                "audio_sample_rate": None, "description": "Clip 2", "created": "2026-12-30T00:00:01",
                "timeline": {"box": "b2", "layout": rules.layout_key(parsed, 1, 39), "mode": "t2va",
                             "settings": rules.box_settings(False, "t2va", w, h, 39, True, "match")},
            }
            media.write_segment_video(os.path.join(folder, entry1["video"]["file"]), b1_imgs, 24.0, 16, None)
            store.save_guide_frame(folder, entry1, b1_imgs[-1])
            store.save_segment(folder, entry1, v1, a1, None)
            media.write_segment_video(
                os.path.join(folder, entry2["video"]["file"]), b2_played_imgs, 24.0, 16,
                (b2_wave[:, ctx_samples:], sr),
            )
            store.save_guide_frame(folder, entry2, cyan_guide)
            store.save_segment(folder, entry2, v2, a2, b2_wave)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1, entry2], "takes": []})

            doc_ext = copy.deepcopy(doc)
            doc_ext["timeline"]["boxes"][1]["cut"] = True
            doc_ext["timeline"]["boxes"][1]["exact"] = True
            ge.apply_extend_clip(doc_ext, box_id="b2", direction="head", delta_frames=17, snap_mode="grid", seed=733)

            cal_wrapper = learned_continuity.CalibratedVAEWrapper(
                _StubCalBaseVAE(h, w), _IdentityCalibrator(), strength=0.75
            )
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
                mock.patch.object(
                    latent_handover, "offgrid_window_video", wraps=latent_handover.offgrid_window_video
                ) as m_offgrid,
            ):
                out_tl = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=_json.dumps(doc_ext["timeline"]),
                    clip=object(), vae=cal_wrapper, audio_vae=object(),
                ).args
                lat_ext, seg_ext = out_tl[2], out_tl[3]

                # 1. offgrid_window_video must receive the CalibratedVAEWrapper (via _resolve_cal_vae())
                m_offgrid.assert_called_once()
                passed_vae = m_offgrid.call_args.args[3]
                self.assertIs(passed_vae, cal_wrapper)

                # 2. SaveSegment with missing base_audio_sample_rate strips base_waveform using ext sample_rate,
                #    and preserves prior take's 24fps cyan _guide.png even when stitched_images is finished magenta.
                sv, sa = lat_ext["samples"].tensors
                ext_imgs_finished = torch.tensor((0.90, 0.10, 0.90), dtype=torch.float32).view(1, 1, 1, 3).expand(56, h, w, 3).clone()
                guide_24 = torch.full((56, h, w, 3), 0.3, dtype=torch.float32)
                ext_audio = {
                    "waveform": torch.full((1, 2, timing.sample_at_frame(56, sr)), 0.2, dtype=torch.float32),
                    "sample_rate": sr,
                }
                nodes.H3C_SaveSegment.execute(
                    seg_ext, {"samples": NestedTensor((sv.clone(), sa.clone()))}, 24.0, False, 16,
                    images=ext_imgs_finished, audio=ext_audio, guide_frames=guide_24,
                )

            man_after = store.load_manifest(folder)
            e2_after = next(e for e in man_after["segments"] if e["index"] == 2)
            # Waveform must have stripped the -0.9 carried context using ext sample_rate
            w_after = store.load_waveform(folder, e2_after)
            self.assertIsNotNone(w_after)
            self.assertGreater(float(w_after.min()), -0.05)
            # _guide.png must preserve prior take's 24fps cyan guide (NOT finished magenta stitched_images)
            saved_guide = store.load_continuation_frame(folder, e2_after)
            self.assertIsNotNone(saved_guide)
            self.assertGreater(float(saved_guide[..., 1].mean()), 0.75)
            self.assertGreater(float(saved_guide[..., 2].mean()), 0.75)
            self.assertLess(float(saved_guide[..., 0].mean()), 0.2)

    def test_head_extend_short_continuing_clip_shrinks_anchor_and_fallbacks(self):
        import json as _json
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, store, timeline as rules, timeline_node, timing

        class _StubShortVAE:
            def __init__(self, height: int, width: int):
                self.height = height
                self.width = width

            def decode(self, z: torch.Tensor) -> torch.Tensor:
                n = timing.frames_for_tokens(int(z.shape[2]))
                return torch.full((n, self.height, self.width, 3), 0.5, dtype=torch.float32)

            def encode(self, pixels: torch.Tensor) -> torch.Tensor:
                tok = timing.tokens_for_frames(int(pixels.shape[0]))
                return torch.full((1, 24, tok, self.height // 16, self.width // 16), 0.5, dtype=torch.float32)

        w, h = 64, 64
        lw, lh = w // 16, h // 16

        def _fake_encode(box_plan, *args, **kwargs):
            tok = timing.tokens_for_frames(box_plan.generated)
            tks = timing.ticks_for_frames(box_plan.generated)
            return ([["cond", {}]], {"samples": NestedTensor((
                torch.zeros(1, 24, tok, lh, lw, dtype=torch.float32),
                torch.zeros(1, 32, 2, tks, dtype=torch.float32),
            ))})

        # Short continuing clip: prior_base_ctx=39, prior_played=17 (total=56f), requested anchor=39f
        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_head_short_cont"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": "39", "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 73, "cut": True, "prompt": "Clip 1"},
                        {"id": "b2", "frames": 17, "cut": False, "prompt": "Short continuing clip"},
                    ],
                },
            }
            parsed = rules.parse(_json.dumps(doc["timeline"]))
            _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=721)
            _, v2, a2 = _make_av_latent(39 + 17, h=lh, w=lw, seed=722)
            entry1 = {
                "index": 1, "stem": store.stem(1), "frames": 73, "context_frames": 0, "carried_audio": False,
                "latent_width": w, "latent_height": h, "video": None, "audio_sample_rate": 32000,
                "description": "Clip 1", "created": "2026-12-30T00:00:00",
                "timeline": {"box": "b1", "layout": rules.layout_key(parsed, 0, 39), "mode": "t2va",
                             "settings": rules.box_settings(True, "t2va", w, h, 39, True, "match")},
            }
            entry2 = {
                "index": 2, "stem": store.stem(2), "frames": 56, "context_frames": 39, "carried_audio": True,
                "latent_width": w, "latent_height": h, "video": None, "audio_sample_rate": 32000,
                "description": "Short continuing clip", "created": "2026-12-30T00:00:01",
                "timeline": {"box": "b2", "layout": rules.layout_key(parsed, 1, 39), "mode": "t2va",
                             "settings": rules.box_settings(False, "t2va", w, h, 39, True, "match")},
            }
            store.save_segment(folder, entry1, v1, a1, None)
            store.save_segment(folder, entry2, v2, a2, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1, entry2], "takes": []})

            doc_ext = copy.deepcopy(doc)
            doc_ext["timeline"]["boxes"][1]["cut"] = True
            doc_ext["timeline"]["boxes"][1]["exact"] = True
            ge.apply_extend_clip(doc_ext, box_id="b2", direction="head", delta_frames=17, snap_mode="grid", seed=723)
            tl_ext_json = _json.dumps(doc_ext["timeline"])

            # 1. With usable VAE: anchor shrinks to 5f (largest 17k+5 <= 17), base padded to 22f, played=34f
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_ok = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_ext_json,
                    clip=object(), vae=_StubShortVAE(h, w), audio_vae=object(),
                ).args
                seg_ok = out_ok[3]
            ge_meta = seg_ok.timeline["generative_extend_stitch"]
            self.assertEqual(ge_meta["anchor_context_frames"], 5)
            self.assertEqual(ge_meta["base_frames"], 22)
            self.assertEqual(ge_meta["base_played"], 17)
            self.assertEqual(ge_meta["base_strip_context_frames"], 39)
            self.assertEqual(seg_ok.timeline.get("played"), 34)

            # 2. Without usable VAE: falls back cleanly to full fresh render with clear note
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out_fb = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=tl_ext_json,
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                seg_fb = out_fb[3]
                notes_fb = "\n".join(x for x in out_fb if isinstance(x, str))
            self.assertNotIn("generative_extend_stitch", seg_fb.timeline or {})
            self.assertIn("fallback", notes_fb.lower())
            self.assertIn("vae", notes_fb.lower())


class GenerativeExtendProtectionTest(unittest.TestCase):
    def _make_box_entry(self, index: int, box_id: str, frames: int, layout: str, settings: dict, *,
                        context_frames: int = 0, w: int = 64, h: int = 64, seed: int = 1):
        from h3_continuity import store, timeline as rules, timeline_node
        empty_slots = rules.Slots("t2va", (), (), None, None, ())
        media_hash = timeline_node.MediaHashes({}, {}).of(empty_slots)
        ref_hash = timeline_node.MediaHashes({}, {}).of(empty_slots, keyframes=False)
        return {
            "index": index,
            "stem": store.stem(index),
            "frames": frames,
            "context_frames": context_frames,
            "carried_audio": context_frames > 0,
            "latent_width": w,
            "latent_height": h,
            "video": None,
            "audio_sample_rate": None,
            "description": f"Clip {box_id}",
            "created": f"2026-12-30T00:00:0{index}",
            "timeline": {
                "box": box_id,
                "layout": layout,
                "mode": "t2va",
                "settings": {**settings, "pin_target_audio": False},
                "media": media_hash,
                "references": ref_hash,
                "guide_chain": "",
                "seed": seed,
            },
        }

    def test_timeline_box1_tail_extend_anchors_to_prior_entry_and_passes_passthrough(self):
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, protection, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        base_frames = 73
        _, base_v, base_a = _make_av_latent(base_frames, h=lh, w=lw, seed=101)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_prot_box1_tail"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": base_frames, "prompt": "Box 1", "seed": 7, "cut": True}],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            entry1 = self._make_box_entry(
                1, "b1", base_frames,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                w=w, h=h,
            )
            store.save_segment(folder, entry1, base_v, base_a, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                return ([["cond", {}]], {"samples": NestedTensor((
                    torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
                ))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_tail, seg_tail = out[2], out[3]

            ps = seg_tail.protection_source
            self.assertIsInstance(ps, dict)
            self.assertEqual(ps["status"], "ready")
            self.assertEqual(ps["mode"], "continuation")
            self.assertIs(ps["same_shot"], True)
            self.assertEqual(ps["source"]["stem"], entry1["stem"])
            self.assertIsNone(protection.passthrough_reason(seg_tail))
            prepared, originals = protection.prepare_latent(lat_tail, seg_tail)
            self.assertIsNotNone(originals)
            self.assertIn("samples", prepared)

    def test_continuing_clip_tail_extend_preserves_upstream_scene_root(self):
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, protection, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        f1, f2 = 73, 68
        _, v1, a1 = _make_av_latent(f1, h=lh, w=lw, seed=201)
        _, v2, a2 = _make_av_latent(39 + f2, h=lh, w=lw, seed=202)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_prot_cont_tail"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": f1, "prompt": "Scene root", "seed": 1, "cut": True},
                        {"id": "b2", "frames": f2, "prompt": "Continuing shot", "seed": 2, "cut": False},
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            e1 = self._make_box_entry(
                1, "b1", f1,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                context_frames=0, w=w, h=h,
            )
            e2 = self._make_box_entry(
                2, "b2", 39 + f2,
                rules.layout_key(parsed_base, 1, 39),
                rules.box_settings(False, "t2va", w, h, 39, True, "match"),
                context_frames=39, w=w, h=h,
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.save_segment(folder, e2, v2, a2, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1, e2], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b2", direction="tail", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                return ([["cond", {}]], {"samples": NestedTensor((
                    torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
                ))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                seg_tail = out[3]

            ps = seg_tail.protection_source
            self.assertEqual(ps["status"], "ready")
            self.assertEqual(ps["mode"], "continuation")
            self.assertIs(ps["same_shot"], True)
            # Upstream scene root (b1) must be preserved instead of replacing with b2 prior_entry
            self.assertEqual(ps["source"]["stem"], e1["stem"])
            self.assertEqual(ps["source"]["timeline"]["box"], "b1")
            self.assertIsNone(protection.passthrough_reason(seg_tail))

    def test_head_extend_prefixless_contract_prepare_latent_framing_and_cache_descriptor(self):
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, protection, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        base_frames = 107  # 32 tokens (> TAIL_ANCHOR_TOKENS=12 so framing match is exercised)
        tokens = timing.tokens_for_frames(base_frames)
        ticks = timing.ticks_for_frames(base_frames)
        # Create spatially structured anchor clip with distinct patterns at opening (0..11), middle (12..21), tail (22..)
        gx = torch.linspace(-1.0, 1.0, lw).view(1, 1, 1, 1, lw)
        gy = torch.linspace(-1.0, 1.0, lh).view(1, 1, 1, lh, 1)
        base_v = torch.zeros(1, 24, tokens, lh, lw, dtype=torch.float32)
        base_v[:, 9, :12] = gx * 2.0
        base_v[:, 9, 12:22] = gy * 2.0
        base_v[:, 9, 22:] = -gx * 2.0
        base_a = torch.randn(1, 32, 2, ticks, generator=torch.Generator().manual_seed(303))

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_prot_head"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": base_frames, "prompt": "Box 1", "seed": 9, "cut": True}],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            entry1 = self._make_box_entry(
                1, "b1", base_frames,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                w=w, h=h,
            )
            store.save_segment(folder, entry1, base_v, base_a, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [entry1], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                return ([["cond", {}]], {"samples": NestedTensor((
                    torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
                ))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_head, seg_head = out[2], out[3]

            ps = seg_head.protection_source
            self.assertEqual(ps["status"], "ready")
            self.assertEqual(ps["mode"], "generative_extend_head")
            self.assertIs(ps["has_prefix_pin"], False)
            self.assertTrue(bool(ps["capstone_suppressed"]))
            self.assertIsNone(seg_head.carried_video)
            self.assertIsNone(protection.passthrough_reason(seg_head))

            front, capstone, desc = protection.load_anchors(seg_head)
            self.assertIsNone(capstone)
            self.assertEqual(desc["mode"], "generative_extend_head")
            self.assertIs(desc["has_prefix_pin"], False)

            # prepare_latent succeeds without ValueError and returns originals=None
            prepared, originals = protection.prepare_latent(lat_head, seg_head, front)
            self.assertIsNone(originals)
            self.assertIn("samples", prepared)

            # cache_descriptor serializes has_prefix_pin=False at top level and anchor descriptor
            cache_desc = protection.cache_descriptor(seg_head)
            self.assertIs(cache_desc["has_prefix_pin"], False)
            self.assertIs(cache_desc["anchor"]["has_prefix_pin"], False)
            self.assertEqual(cache_desc["anchor"]["mode"], "generative_extend_head")

            # load_anchor_clip matches framing against ending_video[:1, :, :1]
            anc_clip, anc_off = protection.load_anchor_clip(seg_head, desc)
            self.assertEqual(anc_clip.shape[2], protection.TAIL_ANCHOR_TOKENS)
            self.assertEqual(anc_off, 0)  # ending_video came from base_v[:, :, :12] (start pattern)

            # If ending_video matches the middle pattern (tokens 10..22), load_anchor_clip shifts window to match it
            seg_mid = copy.copy(seg_head)
            seg_mid.ending_video = base_v[:, :, 15:20].clone()
            anc_mid, off_mid = protection.load_anchor_clip(seg_mid, desc)
            self.assertEqual(anc_mid.shape[2], protection.TAIL_ANCHOR_TOKENS)
            self.assertLessEqual(off_mid, 15)
            self.assertGreater(off_mid + protection.TAIL_ANCHOR_TOKENS, 15)

    def test_head_extend_restored_preserves_ending_video_and_audio_and_logs_mode(self):
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import nodes, protection

        _, base_v, base_a = _make_av_latent(73, h=4, w=4, seed=404)
        ext = ge.build_head_precursor_latent(base_v, base_a, 17, context_frames=39, carry_audio=True)
        seg = nodes.SegmentPlan(
            sequence=None,
            context_frames=0,
            carried_ticks=0,
            frames=ext["run_total_frames"],
            latent_size=(4, 4),
            carried_video=None,
            carried_audio=None,
            ending_video=ext["ending_video"],
            ending_audio=ext["ending_audio"],
            protection_source={
                "status": "ready",
                "mode": "generative_extend_head",
                "has_prefix_pin": False,
                "same_shot": True,
                "context_noise": False,
                "capstone_suppressed": "Generative head extend holds the ending.",
            },
        )
        v_in, a_in = ext["samples"].tensors
        noisy_v = torch.randn_like(v_in)
        noisy_a = torch.randn_like(a_in)
        restored = protection._restored(
            NestedTensor((noisy_v, noisy_a)),
            (tuple(v_in.shape), tuple(a_in.shape)),
            seg,
            originals=None,
            core=None,
            internal=False,
        )
        rv, ra = restored.tensors
        end_v_tok = seg.ending_video.shape[2]
        self.assertTrue(torch.equal(rv[:, :, -end_v_tok:], seg.ending_video))
        # Lead-in tokens remain the sampled noisy_v values
        self.assertTrue(torch.equal(rv[:, :, :-end_v_tok], noisy_v[:, :, :-end_v_tok]))
        end_a_start = timing.audio_tail_start(
            seg.frames, ra.shape[-1], timing.frames_for_tokens(end_v_tok)
        )
        self.assertTrue(
            torch.equal(ra[..., end_a_start:end_a_start + seg.ending_audio.shape[-1]], seg.ending_audio)
        )

        # Verify H3C_ContinuityProtection.execute logs clear 'generative head extend' label
        front = base_v[:, :, :1].clone()
        descriptor = {
            "method": protection.METHOD,
            "mode": "generative_extend_head",
            "has_prefix_pin": False,
            "source_box": "b1",
            "source_index": 1,
            "source_stamp": [1, 2],
            "capstone_suppressed": "Generative head extend holds the ending.",
        }
        fake_model = SimpleNamespace(model_options={})
        fake_receipt = protection.ProtectionReceipt()
        latent = {"samples": ext["samples"], "noise_mask": ext["noise_mask"]}
        with (
            mock.patch.object(protection, "load_anchors", return_value=(front, None, descriptor)),
            mock.patch.object(protection, "patch_model", return_value=(fake_model, fake_receipt)),
        ):
            _, _, owned, msg = protection.H3C_ContinuityProtection.execute(
                fake_model, latent, seg, enabled=True
            ).args
        self.assertIn("generative head extend", msg)
        self.assertIs(owned.protection_receipt, fake_receipt)

    def test_same_scene_cut_memory_tail_and_head_extend(self):
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, protection, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, b1_v, b1_a = _make_av_latent(73, h=lh, w=lw, seed=601)
        _, b2_v, b2_a = _make_av_latent(73, h=lh, w=lw, seed=602)

        def _fake_encode(box_plan, *args, **kwargs):
            tok = timing.tokens_for_frames(box_plan.generated)
            tks = timing.ticks_for_frames(box_plan.generated)
            return ([["cond", {}]], {"samples": NestedTensor((
                torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
            ))})

        for direction in ("tail", "head"):
            with self.subTest(direction=direction), tempfile.TemporaryDirectory() as tmp:
                seq_name = f"ge_prot_cut_{direction}"
                folder = os.path.join(tmp, seq_name)
                os.makedirs(folder, exist_ok=True)
                doc = {
                    "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                    "timeline": {
                        "version": 1,
                        "boxes": [
                            {"id": "b1", "frames": 73, "prompt": "Scene root", "seed": 1, "cut": True},
                            {"id": "b2", "frames": 73, "prompt": "Same-scene cut", "seed": 2, "cut": True, "new_scene": False, "memory": "scene"},
                        ],
                    },
                }
                parsed_base = rules.parse(json.dumps(doc["timeline"]))
                e1 = self._make_box_entry(
                    1, "b1", 73,
                    rules.layout_key(parsed_base, 0, 39),
                    rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                    w=w, h=h,
                )
                e2 = self._make_box_entry(
                    2, "b2", 73,
                    rules.layout_key(parsed_base, 1, 39),
                    rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                    w=w, h=h,
                )
                store.save_segment(folder, e1, b1_v, b1_a, None)
                store.save_segment(folder, e2, b2_v, b2_a, None)
                store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1, e2], "takes": []})

                plan = ge.apply_extend_clip(doc, box_id="b2", direction=direction, delta_frames=17, snap_mode="grid")
                self.assertTrue(plan.needs_generation)

                with (
                    mock.patch.object(nodes, "sequences_root", return_value=tmp),
                    mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
                ):
                    out = timeline_node.H3C_Timeline.execute(
                        name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                        ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                        clip=object(), vae=object(), audio_vae=object(),
                    ).args
                    lat_ext, seg_ext = out[2], out[3]

                ps = seg_ext.protection_source
                self.assertEqual(ps["status"], "ready")
                # Upstream scene root b1 is preserved with same_shot=False
                self.assertEqual(ps["source"]["stem"], "seg_0001")
                self.assertIs(ps["same_shot"], False)
                self.assertIsNone(protection.passthrough_reason(seg_ext))

                front, capstone, desc = protection.load_anchors(seg_ext)
                prepared, originals = protection.prepare_latent(lat_ext, seg_ext, front)
                self.assertIn("samples", prepared)

                if direction == "tail":
                    self.assertEqual(ps["mode"], "continuation")
                    self.assertEqual(ps["capstone_suppressed"], "")
                    self.assertIsNotNone(seg_ext.carried_video)
                    self.assertIsNotNone(capstone)
                    self.assertIsNotNone(originals)
                    self.assertEqual(desc["mode"], "continuation")
                else:
                    self.assertEqual(ps["mode"], "generative_extend_head")
                    self.assertIs(ps["has_prefix_pin"], False)
                    self.assertEqual(ps["capstone_suppressed"], "Generative head extend holds the ending.")
                    self.assertIsNone(seg_ext.carried_video)
                    self.assertIsNone(capstone)
                    self.assertIsNone(originals)
                    self.assertEqual(desc["mode"], "generative_extend_head")

    def test_invalid_direction_raises_value_error(self):
        from h3_continuity import protection

        prior = {"index": 1, "stem": "seg_0001"}
        skip_base = {"status": "skip", "reason": "Fresh clip or track gap: no carried chain."}
        for bad_dir in ("", None, "head_precursor", "tail_continuation", "middle"):
            with self.subTest(direction=bad_dir):
                with self.assertRaisesRegex(ValueError, "invalid generative extend direction"):
                    protection.generative_extend_source_info(None, 0, prior, bad_dir, skip_base)

    def test_fresh_clip_imported_prior_and_strict_prepare_latent_guardrails(self):
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, protection, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        # 1. Ordinary fresh clip without ge_active returns status='skip' and passes through
        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_prot_fresh"
            doc_tl = {"version": 1, "boxes": [{"id": "b1", "frames": 73, "prompt": "Fresh clip", "seed": 1, "cut": True}]}

            def _fake_encode(box_plan, *args, **kwargs):
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                return ([["cond", {}]], {"samples": NestedTensor((
                    torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
                ))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc_tl),
                    clip=object(), vae=object(), audio_vae=object(),
                ).args
                lat_fresh, seg_fresh = out[2], out[3]

            self.assertEqual(seg_fresh.protection_source["status"], "skip")
            self.assertIsNotNone(protection.passthrough_reason(seg_fresh))
            fake_model = SimpleNamespace(model_options={})
            out_m, out_l, out_s, msg = protection.H3C_ContinuityProtection.execute(
                fake_model, lat_fresh, seg_fresh, enabled=True
            ).args
            self.assertIs(out_m, fake_model)
            self.assertIs(out_l, lat_fresh)
            self.assertIn("passed through", msg)

        # 2. Imported or latentless prior_entry returns clean status='skip'
        skip_base = {"status": "skip", "reason": "Fresh clip or track gap: no carried chain."}
        imp = protection.generative_extend_source_info(
            None, 0, {"index": 1, "stem": "seg_0001", "imported": True}, "tail", skip_base
        )
        self.assertEqual(imp["status"], "skip")
        no_lat = protection.generative_extend_source_info(
            None, 0, {"index": 1, "stem": "seg_0001", "has_latents": False}, "head", skip_base
        )
        self.assertEqual(no_lat["status"], "skip")
        missing = protection.generative_extend_source_info(None, 0, None, "tail", skip_base)
        self.assertEqual(missing["status"], "skip")

        # 3. prepare_latent remains strict when carried_video is None outside cut_memory or prefixless modes
        lat_strict, _, _ = _make_av_latent(73, h=4, w=4, seed=505)
        seg_strict = nodes.SegmentPlan(
            sequence=None, context_frames=0, carried_ticks=0, frames=73, latent_size=(4, 4),
            carried_video=None, carried_audio=None,
            protection_source={"status": "ready", "mode": "continuation", "context_noise": False},
        )
        with self.assertRaisesRegex(ValueError, "carried"):
            protection.prepare_latent(lat_strict, seg_strict)


class GenerativeExtendConditioningAndKeyframeGuardTest(unittest.TestCase):
    def _make_entry(
        self,
        index: int,
        box_id: str,
        frames: int,
        layout: str,
        settings: dict,
        *,
        context_frames: int = 0,
        w: int = 64,
        h: int = 64,
        seed: int = 1,
        mode: str = "t2va",
        exit_motion: float | None = None,
        slots=None,
        images: dict | None = None,
        audios: dict | None = None,
    ):
        from h3_continuity import store, timeline as rules, timeline_node

        eff_slots = slots or rules.Slots(mode, (), (), None, None, ())
        media_hashes = timeline_node.MediaHashes(images or {}, audios or {})
        entry = {
            "index": index,
            "stem": store.stem(index),
            "frames": frames,
            "context_frames": context_frames,
            "carried_audio": context_frames > 0,
            "latent_width": w,
            "latent_height": h,
            "video": None,
            "audio_sample_rate": 32000,
            "description": f"Clip {box_id}",
            "created": f"2026-12-30T00:00:0{index}",
            "timeline": {
                "box": box_id,
                "layout": layout,
                "mode": mode,
                "settings": {**settings, "pin_target_audio": False},
                "media": media_hashes.of(eff_slots),
                "references": media_hashes.of(eff_slots, keyframes=False),
                "guide_chain": "",
                "seed": seed,
            },
        }
        if exit_motion is not None:
            entry["exit_motion"] = exit_motion
        return entry

    def _make_stub_core(self, lh: int, lw: int):
        from comfy.nested_tensor import NestedTensor

        class _Out:
            def __init__(self, *args):
                self.args = args

        class _StubI2V:
            @classmethod
            def execute(cls, clip, vae, prompt, width, height, generated, *, first_frame=None, last_frame=None):
                tok = timing.tokens_for_frames(generated)
                tks = timing.ticks_for_frames(generated)
                kfs = []
                if first_frame is not None:
                    kfs.append({
                        "resolved_frame_index": 0,
                        "latent": torch.full((1, 24, 1, lh, lw), float(first_frame.mean())),
                    })
                if last_frame is not None:
                    kfs.append({
                        "resolved_frame_index": generated - 1,
                        "latent": torch.full((1, 24, 1, lh, lw), float(last_frame.mean())),
                    })
                meta = {"minimax_keyframes": kfs} if kfs else {}
                pos = [[torch.zeros((1, 4, 8)), meta]]
                lat = {"samples": NestedTensor((torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)))}
                return _Out(pos, lat)

        class _StubAddGuide:
            @classmethod
            def execute(cls, positive, latent, frame_idx, *, vae=None, image=None):
                val = float(image.mean()) if isinstance(image, torch.Tensor) else 1.0
                out = []
                for emb, meta in positive:
                    kfs = list(meta.get("minimax_keyframes", []))
                    kfs.append({
                        "resolved_frame_index": frame_idx,
                        "latent": torch.full((1, 24, 1, lh, lw), val),
                    })
                    out.append([emb, {**meta, "minimax_keyframes": kfs}])
                return _Out(out)

        return SimpleNamespace(
            MiniMaxH3ImageToVideo=_StubI2V,
            MiniMaxH3AddGuide=_StubAddGuide,
        )

    def test_builder_keyframe_sanitization_guard_tail_and_head(self):
        import math

        _, base_v, base_a = _make_av_latent(73, h=4, w=4, seed=801)
        dummy_lat = torch.ones((1, 24, 1, 4, 4))
        dummy_audio_kf = torch.ones((1, 32, 2, 10))

        # 1. Tail builder: anchor=39, new=17, total=56 -> frozen [0..38], generated [39..55] and -1
        tail_pos = [[
            torch.zeros((1, 4, 8)),
            {
                "pooled_output": None,
                "minimax_keyframes": [
                    {"resolved_frame_index": 0, "latent": dummy_lat},
                    {"resolved_frame_index": 38, "latent": dummy_lat},
                    {"resolved_frame_index": -20, "latent": dummy_lat},  # 56 - 20 = 36 (frozen)
                    {"resolved_frame_index": 39, "latent": dummy_lat},
                    {"resolved_frame_index": 55, "latent": dummy_lat},
                    {"resolved_frame_index": -1, "latent": dummy_lat},
                    {"resolved_frame_index": 0, "audio_latent": dummy_audio_kf},
                ],
            },
        ]]
        orig_tail_kfs = list(tail_pos[0][1]["minimax_keyframes"])
        res_tail = ge.build_tail_extend_latent(base_v, base_a, 17, context_frames=39, positive=tail_pos)
        # Input must not be mutated
        self.assertEqual(len(tail_pos[0][1]["minimax_keyframes"]), len(orig_tail_kfs))
        kept_tail = res_tail["positive"][0][1]["minimax_keyframes"]
        kept_tail_video_idx = [kf["resolved_frame_index"] for kf in kept_tail if kf.get("latent") is not None]
        self.assertEqual(kept_tail_video_idx, [39, 55, -1])
        kept_tail_audio = [kf for kf in kept_tail if kf.get("audio_latent") is not None]
        self.assertEqual(len(kept_tail_audio), 1)

        # When all tail keyframes are in frozen prefix, minimax_keyframes key is removed cleanly
        tail_only_frozen = [[torch.zeros((1, 4, 8)), {"minimax_keyframes": [{"resolved_frame_index": 0, "latent": dummy_lat}]}]]
        res_tail_empty = ge.build_tail_extend_latent(base_v, base_a, 17, context_frames=39, positive=tail_only_frozen)
        self.assertNotIn("minimax_keyframes", res_tail_empty["positive"][0][1])

        # 2. Head builder: anchor=39, new=17, total=56 -> generated [0..16], frozen [17..55], out-of-range >=56, and -1
        head_pos = [[
            torch.zeros((1, 4, 8)),
            {
                "pooled_output": None,
                "minimax_keyframes": [
                    {"resolved_frame_index": 0, "latent": dummy_lat},
                    {"resolved_frame_index": 16, "latent": dummy_lat},
                    {"resolved_frame_index": 17, "latent": dummy_lat},
                    {"resolved_frame_index": 55, "latent": dummy_lat},
                    {"resolved_frame_index": 72, "latent": dummy_lat},   # >= run_total_frames (56) must be stripped
                    {"resolved_frame_index": -1, "latent": dummy_lat},
                    {"resolved_frame_index": -5, "latent": dummy_lat},   # 56 - 5 = 51 (frozen)
                ],
            },
        ]]
        orig_head_kfs = list(head_pos[0][1]["minimax_keyframes"])
        res_head = ge.build_head_pre_extend_latent(
            base_v, base_a, 17, context_frames=39, audio_continuation="guide", positive=head_pos
        )
        # Input must not be mutated
        self.assertEqual(len(head_pos[0][1]["minimax_keyframes"]), len(orig_head_kfs))
        kept_head = res_head["positive"][0][1]["minimax_keyframes"]
        kept_head_video_idx = [kf["resolved_frame_index"] for kf in kept_head if kf.get("latent") is not None]
        self.assertEqual(kept_head_video_idx, [0, 16])
        # Audio guide injected after sanitization must still be present
        kept_head_audio = [kf for kf in kept_head if kf.get("audio_latent") is not None]
        self.assertEqual(len(kept_head_audio), 1)

        # When all head keyframes are in frozen suffix (including -1 and >= run_total_frames), minimax_keyframes is removed
        head_only_frozen = [[
            torch.zeros((1, 4, 8)),
            {"minimax_keyframes": [
                {"resolved_frame_index": -1, "latent": dummy_lat},
                {"resolved_frame_index": 17, "latent": dummy_lat},
                {"resolved_frame_index": 72, "latent": dummy_lat},
            ]},
        ]]
        res_head_empty = ge.build_head_pre_extend_latent(base_v, base_a, 17, context_frames=39, positive=head_only_frozen)
        self.assertNotIn("minimax_keyframes", res_head_empty["positive"][0][1])

        # 3. Direct edge cases for _sanitize_anchor_keyframes: empty [], meta non-aliasing, bool, and non-finite floats
        orig_empty_meta = {"pooled_output": "keep", "minimax_keyframes": []}
        sanitized_empty = ge._sanitize_anchor_keyframes(
            [[torch.zeros((1, 4, 8)), orig_empty_meta]],
            direction="head",
            anchor_context_frames=39,
            generated_new_frames=17,
            run_total_frames=56,
        )
        self.assertNotIn("minimax_keyframes", sanitized_empty[0][1])
        self.assertEqual(sanitized_empty[0][1]["pooled_output"], "keep")
        self.assertIsNot(sanitized_empty[0][1], orig_empty_meta)
        # Caller meta must remain untouched (no aliasing)
        sanitized_empty[0][1]["pooled_output"] = "mutated"
        self.assertEqual(orig_empty_meta["pooled_output"], "keep")
        self.assertEqual(orig_empty_meta["minimax_keyframes"], [])

        edge_kfs = [
            {"resolved_frame_index": True, "latent": dummy_lat},
            {"resolved_frame_index": False, "latent": dummy_lat},
            {"resolved_frame_index": float("nan"), "latent": dummy_lat},
            {"resolved_frame_index": float("inf"), "latent": dummy_lat},
            {"resolved_frame_index": float("-inf"), "latent": dummy_lat},
            {"resolved_frame_index": 56, "latent": dummy_lat},
            {"resolved_frame_index": 100, "latent": dummy_lat},
        ]
        sanitized_edges = ge._sanitize_anchor_keyframes(
            [[torch.zeros((1, 4, 8)), {"minimax_keyframes": edge_kfs}]],
            direction="head",
            anchor_context_frames=39,
            generated_new_frames=17,
            run_total_frames=56,
        )
        kept_edge_rfis = [kf["resolved_frame_index"] for kf in sanitized_edges[0][1]["minimax_keyframes"]]
        # bool and non-finite floats are ignored/preserved; out-of-range 56 and 100 are stripped
        self.assertEqual(len(kept_edge_rfis), 5)
        self.assertIs(kept_edge_rfis[0], True)
        self.assertIs(kept_edge_rfis[1], False)
        self.assertTrue(math.isnan(kept_edge_rfis[2]))
        self.assertEqual(kept_edge_rfis[3], float("inf"))
        self.assertEqual(kept_edge_rfis[4], float("-inf"))

    def test_continuing_tail_extend_anchors_to_prior_entry_not_predecessor(self):
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=811)
        _, v2, a2 = _make_av_latent(39 + 68, h=lh, w=lw, seed=812)
        v1 = torch.full_like(v1, 0.25)
        v2 = torch.full_like(v2, 0.75)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_cont_tail_mem"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "continuation_guide": "auto",
                    "boxes": [
                        {"id": "b1", "frames": 73, "prompt": "Box 1", "seed": 1, "cut": True},
                        {"id": "b2", "frames": 68, "prompt": "Box 2", "seed": 2, "cut": False},
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            e1 = self._make_entry(
                1, "b1", 73,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                context_frames=0, w=w, h=h, exit_motion=9.5,
            )
            e2 = self._make_entry(
                2, "b2", 39 + 68,
                rules.layout_key(parsed_base, 1, 39),
                rules.box_settings(False, "t2va", w, h, 39, True, "match"),
                context_frames=39, w=w, h=h, exit_motion=0.15,
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.save_segment(folder, e2, v2, a2, None)
            img1 = torch.full((1, h, w, 3), 0.1, dtype=torch.float32)
            img2 = torch.full((1, h, w, 3), 0.9, dtype=torch.float32)
            store.save_guide_frame(folder, e1, img1)
            store.save_guide_frame(folder, e2, img2)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1, e2], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b2", direction="tail", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            captured = {}

            def _capture_encode(box_plan, *args, **kwargs):
                captured["box_plan"] = box_plan
                captured["kwargs"] = dict(kwargs)
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                return ([["cond", {}]], {"samples": NestedTensor((
                    torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
                ))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_capture_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=object(), audio_vae=object(),
                ).args

            kw = captured["kwargs"]
            # Must derive carried_video, exit_motion, and continuation_image from prior_entry (b2), never previous (b1)
            self.assertTrue(torch.allclose(kw["carried_video"], v2[:1, :, -12:]))
            self.assertEqual(kw["exit_motion"], 0.15)
            self.assertIsNotNone(kw.get("continuation_image"))
            self.assertGreater(float(kw["continuation_image"].mean()), 0.8)
            # Status notes must come from prior_entry (b2), not b1's exit_motion=9.5
            notes_text = "\n".join(x for x in out if isinstance(x, str))
            self.assertNotIn("9.50", notes_text)
            self.assertIn("Continuation guide:", notes_text)

    def test_fresh_tail_extend_injects_carry_strips_first_and_keeps_last_and_memories(self):
        import os
        import tempfile
        from unittest import mock

        from h3_continuity import conditioning, nodes, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=821)
        _, v2, a2 = _make_av_latent(73, h=lh, w=lw, seed=822)
        v2 = torch.full_like(v2, 0.65)
        img_first = torch.full((1, h, w, 3), 0.15, dtype=torch.float32)
        img_last = torch.full((1, h, w, 3), 0.85, dtype=torch.float32)
        img_guide2 = torch.full((1, h, w, 3), 0.55, dtype=torch.float32)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_fresh_tail_mem"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "continuation_guide": "auto",
                    "boxes": [
                        {"id": "b1", "frames": 73, "prompt": "Scene root", "seed": 1, "cut": True},
                        {
                            "id": "b2",
                            "frames": 73,
                            "prompt": "Fresh clip with first and last",
                            "seed": 2,
                            "cut": True,
                            "first": "image1",
                            "last": "image2",
                            "memory": "scene",
                        },
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            slots_b2 = rules.box_slots(parsed_base, 1, 39)
            e1 = self._make_entry(
                1, "b1", 73,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                w=w, h=h,
            )
            e2 = self._make_entry(
                2, "b2", 73,
                rules.layout_key(parsed_base, 1, 39),
                rules.box_settings(True, slots_b2.mode, w, h, 39, True, "match"),
                w=w, h=h, mode=slots_b2.mode, exit_motion=0.1, slots=slots_b2,
                images={"image1": img_first, "image2": img_last},
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.save_segment(folder, e2, v2, a2, None)
            store.save_guide_frame(folder, e2, img_guide2)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1, e2], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b2", direction="tail", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            stub_core = self._make_stub_core(lh, lw)
            encode_calls = []
            orig_encode = conditioning.encode

            def _spy_encode(box_plan, *args, **kwargs):
                encode_calls.append((box_plan, dict(kwargs)))
                return orig_encode(box_plan, *args, **kwargs)

            class _StubVAE:
                def decode(self, z):
                    n = timing.frames_for_tokens(int(z.shape[2]))
                    return torch.full((n, h, w, 3), 0.5, dtype=torch.float32)

            preview_first = torch.full((1, h, w, 3), 0.12, dtype=torch.float32)
            preview_last = torch.full((1, h, w, 3), 0.88, dtype=torch.float32)

            def _fake_load_preview(path):
                return preview_first if path == "first_preview.png" else preview_last

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "_core", return_value=stub_core),
                mock.patch.object(conditioning, "encode", side_effect=_spy_encode),
                mock.patch.object(rules, "frame_guides", return_value=[(0, "first_preview.png"), (89, "last_preview.png")]),
                mock.patch.object(timeline_node.shot_preview, "load_image", side_effect=_fake_load_preview),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=_StubVAE(), audio_vae=object(),
                    images={"image1": img_first, "image2": img_last},
                ).args

            pos_out = out[0]
            self.assertEqual(len(encode_calls), 1)
            ext_box_arg, kw = encode_calls[0]
            # slots.first must be cleared on ext_box, while slots.last, endpoint_images["last"], and visual memories are preserved
            self.assertIsNone(ext_box_arg.slots.first)
            self.assertEqual(ext_box_arg.slots.last, "image2")
            self.assertIn("endpoint_images", kw)
            self.assertNotIn("first", kw["endpoint_images"])
            self.assertIn("last", kw["endpoint_images"])
            self.assertTrue(torch.allclose(kw["endpoint_images"]["last"], preview_last))
            self.assertIn("memories", kw)
            self.assertTrue(torch.allclose(kw["carried_video"], v2[:1, :, -12:]))
            self.assertEqual(kw["exit_motion"], 0.1)
            self.assertIsNotNone(kw.get("continuation_image"))
            self.assertAlmostEqual(float(kw["continuation_image"].mean()), 0.55, places=1)

            # Final positive conditioning must have NO keyframe at frame 0, guide at ge_anchor_ctx=39, and last at 55
            kfs = pos_out[0][1].get("minimax_keyframes", [])
            rfi_list = [kf["resolved_frame_index"] for kf in kfs]
            self.assertNotIn(0, rfi_list)
            self.assertIn(39, rfi_list)
            self.assertIn(55, rfi_list)

            # When continuation_guide is False, fresh tail extend omits carry and guide keyframe
            doc_off = copy.deepcopy(doc)
            doc_off["timeline"]["continuation_guide"] = False
            encode_calls.clear()
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "_core", return_value=stub_core),
                mock.patch.object(conditioning, "encode", side_effect=_spy_encode),
            ):
                out_off = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc_off["timeline"]),
                    clip=object(), vae=_StubVAE(), audio_vae=object(),
                    images={"image1": img_first, "image2": img_last},
                ).args
            _, kw_off = encode_calls[0]
            self.assertNotIn("carried_video", kw_off)
            self.assertNotIn("exit_motion", kw_off)
            self.assertNotIn("continuation_image", kw_off)
            rfi_off = [kf["resolved_frame_index"] for kf in out_off[0][0][1].get("minimax_keyframes", [])]
            self.assertNotIn(0, rfi_off)
            self.assertNotIn(39, rfi_off)

    def test_head_extend_clears_endpoints_and_slots_while_preserving_visual_memories(self):
        import os
        import tempfile
        from unittest import mock

        from h3_continuity import conditioning, nodes, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=831)
        _, v2, a2 = _make_av_latent(73, h=lh, w=lw, seed=832)
        img_first = torch.full((1, h, w, 3), 0.2, dtype=torch.float32)
        img_last = torch.full((1, h, w, 3), 0.8, dtype=torch.float32)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_head_clear_ep"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 73, "prompt": "Opening scene", "seed": 1, "cut": True, "first": "image1"},
                        {
                            "id": "b2",
                            "frames": 73,
                            "prompt": "Second clip with first, last, loop",
                            "seed": 2,
                            "cut": True,
                            "first": "image1",
                            "last": "image2",
                            "memory": "scene",
                            "loop_to_start": True,
                        },
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            slots_b1 = rules.box_slots(parsed_base, 0, 39)
            slots_b2 = rules.box_slots(parsed_base, 1, 39)
            e1 = self._make_entry(
                1, "b1", 73,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, slots_b1.mode, w, h, 39, True, "match"),
                w=w, h=h, mode=slots_b1.mode, slots=slots_b1,
                images={"image1": img_first, "image2": img_last},
            )
            e2 = self._make_entry(
                2, "b2", 73,
                rules.layout_key(parsed_base, 1, 39),
                rules.box_settings(True, slots_b2.mode, w, h, 39, True, "match"),
                w=w, h=h, mode=slots_b2.mode, slots=slots_b2,
                images={"image1": img_first, "image2": img_last},
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.save_segment(folder, e2, v2, a2, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1, e2], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b2", direction="head", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            stub_core = self._make_stub_core(lh, lw)
            encode_calls = []
            orig_encode = conditioning.encode

            def _spy_encode(box_plan, *args, **kwargs):
                encode_calls.append((box_plan, dict(kwargs)))
                return orig_encode(box_plan, *args, **kwargs)

            class _StubVAE:
                def decode(self, z):
                    n = timing.frames_for_tokens(int(z.shape[2]))
                    return torch.full((n, h, w, 3), 0.5, dtype=torch.float32)

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "_core", return_value=stub_core),
                mock.patch.object(conditioning, "encode", side_effect=_spy_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=_StubVAE(), audio_vae=object(),
                    images={"image1": img_first, "image2": img_last},
                ).args

            pos_out = out[0]
            self.assertEqual(len(encode_calls), 1)
            ext_box_arg, kw = encode_calls[0]
            # Head extension must clear both slots.first and slots.last and omit endpoint/continuation args
            self.assertIsNone(ext_box_arg.slots.first)
            self.assertIsNone(ext_box_arg.slots.last)
            for forbidden in ("carried_video", "exit_motion", "continuation_image", "endpoint_images"):
                self.assertNotIn(forbidden, kw)
            # Visual memory entries must be preserved
            self.assertIn("memories", kw)
            # Final positive conditioning must have ZERO minimax_keyframes at frame 0 or in frozen suffix [17..55]
            kfs = pos_out[0][1].get("minimax_keyframes", [])
            self.assertEqual(kfs, [])
            # Deferred loop-to-start note must NOT be emitted when head extend drops endpoint_images["last"]
            notes_text = "\n".join(x for x in out if isinstance(x, str))
            self.assertNotIn("Loop to start:", notes_text)

    def test_head_extend_flf_refmods_preserves_non_endpoint_refs_refmods_and_audios(self):
        import os
        import tempfile
        from unittest import mock

        from h3_continuity import conditioning, frame_refmods, nodes, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=841)
        img_first = torch.full((1, h, w, 3), 0.2, dtype=torch.float32)
        img_ref = torch.full((1, h, w, 3), 0.6, dtype=torch.float32)
        audio_ref = {"waveform": torch.zeros((1, 2, 16000), dtype=torch.float32), "sample_rate": 16000}

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_head_flf_refmods"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "refmods": [{"slot": "image3", "kind": "image", "name": "hero_mod", "strength": 1.0}],
                    "boxes": [
                        {
                            "id": "b1",
                            "frames": 73,
                            "prompt": "Hero @image2 and @image3 with @audio1",
                            "seed": 1,
                            "cut": True,
                            "first": "image1",
                            "flf_refmods": True,
                        },
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            slots_b1 = rules.box_slots(parsed_base, 0, 39)
            self.assertEqual(slots_b1.mode, "flf2va")
            self.assertEqual(slots_b1.first, "image1")
            self.assertEqual(slots_b1.image_inputs, ["image2"])
            self.assertEqual(len(slots_b1.refmods), 1)
            self.assertEqual(slots_b1.audio_inputs, ["audio1"])

            e1 = self._make_entry(
                1, "b1", 73,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, slots_b1.mode, w, h, 39, True, "match"),
                w=w, h=h, mode=slots_b1.mode, slots=slots_b1,
                images={"image1": img_first, "image2": img_ref},
                audios={"audio1": audio_ref},
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b1", direction="head", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            stub_core = self._make_stub_core(lh, lw)
            prepare_calls = []

            def _fake_prepare(clip, vae, references, refs, audios=(), audio_vae=None):
                prepare_calls.append({
                    "num_references": len(references),
                    "refs": list(refs),
                    "num_audios": len(audios),
                })
                return clip, [{"kind": "image", "marker": "flf_refmods_kept"}]

            from h3_continuity import refmods as refmods_mod

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "_core", return_value=stub_core),
                mock.patch.object(frame_refmods, "prepare", side_effect=_fake_prepare),
                mock.patch.object(refmods_mod, "resolve", return_value=None),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=object(), audio_vae=object(),
                    images={"image1": img_first, "image2": img_ref},
                    audios={"audio1": audio_ref},
                ).args

            # frame_refmods.prepare MUST be invoked even though head extend cleared slots.first and set fresh=True
            self.assertEqual(len(prepare_calls), 1)
            self.assertEqual(prepare_calls[0]["num_references"], 1)  # image2 (non-endpoint), first was cleared
            self.assertEqual(len(prepare_calls[0]["refs"]), 1)       # image3 RefMod
            self.assertEqual(prepare_calls[0]["num_audios"], 1)      # audio1
            pos_out = out[0]
            self.assertEqual(pos_out[0][1].get("minimax_refs"), [{"kind": "image", "marker": "flf_refmods_kept"}])
            self.assertNotIn("minimax_keyframes", pos_out[0][1])

    def test_tail_extend_first_only_clip_normalizes_mode_to_t2va_for_auto_guide(self):
        import os
        import tempfile
        from unittest import mock

        from h3_continuity import conditioning, nodes, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=851)
        img_first = torch.full((1, h, w, 3), 0.25, dtype=torch.float32)
        img_guide1 = torch.full((1, h, w, 3), 0.75, dtype=torch.float32)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_tail_first_only_t2va"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "continuation_guide": "auto",
                    "boxes": [
                        {"id": "b1", "frames": 73, "prompt": "First-only fresh shot", "seed": 1, "cut": True, "first": "image1"},
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            slots_b1 = rules.box_slots(parsed_base, 0, 39)
            self.assertEqual(slots_b1.mode, "flf2va")
            e1 = self._make_entry(
                1, "b1", 73,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, slots_b1.mode, w, h, 39, True, "match"),
                w=w, h=h, mode=slots_b1.mode, exit_motion=9.5, slots=slots_b1,
                images={"image1": img_first},
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.save_guide_frame(folder, e1, img_guide1)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1], "takes": []})

            plan = ge.apply_extend_clip(doc, box_id="b1", direction="tail", delta_frames=17, snap_mode="grid")
            self.assertTrue(plan.needs_generation)

            stub_core = self._make_stub_core(lh, lw)
            encode_calls = []
            orig_encode = conditioning.encode

            def _spy_encode(box_plan, *args, **kwargs):
                encode_calls.append((box_plan, dict(kwargs)))
                return orig_encode(box_plan, *args, **kwargs)

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "_core", return_value=stub_core),
                mock.patch.object(conditioning, "encode", side_effect=_spy_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=object(), audio_vae=object(),
                    images={"image1": img_first},
                ).args

            ext_box_arg, kw = encode_calls[0]
            # Clearing slots.first on a first-only clip normalizes mode to t2va so auto-guide keeps the visual anchor
            self.assertEqual(ext_box_arg.slots.mode, "t2va")
            self.assertIsNotNone(kw.get("continuation_image"))
            notes_text = "\n".join(x for x in out if isinstance(x, str))
            self.assertIn("auto-enabled for t2va continuation", notes_text)

    def test_continuing_head_extend_strips_predecessor_carry_and_notes(self):
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, latent_handover, nodes, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=861)
        _, v2, a2 = _make_av_latent(56, h=lh, w=lw, seed=862)
        img1 = torch.full((1, h, w, 3), 0.1, dtype=torch.float32)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_cont_head_strip"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "continuation_guide": "auto",
                    "boxes": [
                        {"id": "b1", "frames": 73, "prompt": "Box 1", "seed": 1, "cut": True},
                        {"id": "b2", "frames": 56, "prompt": "Box 2", "seed": 2, "cut": False},
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            e1 = self._make_entry(
                1, "b1", 73,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                context_frames=0, w=w, h=h, exit_motion=9.5,
            )
            e2 = self._make_entry(
                2, "b2", 56,
                rules.layout_key(parsed_base, 1, 39),
                rules.box_settings(True, "t2va", w, h, 39, True, "match"),
                context_frames=0, w=w, h=h, exit_motion=0.2,
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.save_segment(folder, e2, v2, a2, None)
            store.save_guide_frame(folder, e1, img1)
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1, e2], "takes": []})

            # Attach a head generative_extend spec directly on continuing b2 (cut=False, exact=True) to exercise predecessor carry stripping
            doc["timeline"]["boxes"][1]["frames"] = 56 + 17
            doc["timeline"]["boxes"][1]["exact"] = True
            doc["timeline"]["boxes"][1]["generative_extend"] = {
                "direction": "head",
                "generated_new_frames": 17,
                "previous_rendered_frames": 56,
                "anchor_context_frames": 39,
            }

            captured = {}

            def _capture_encode(box_plan, *args, **kwargs):
                captured["box_plan"] = box_plan
                captured["kwargs"] = dict(kwargs)
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                return ([["cond", {}]], {"samples": NestedTensor((
                    torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
                ))})

            class _StubVAE:
                def decode(self, z):
                    n = timing.frames_for_tokens(int(z.shape[2]))
                    return torch.full((n, h, w, 3), 0.5, dtype=torch.float32)

                def encode(self, px):
                    return torch.zeros((1, 24, timing.tokens_for_frames(int(px.shape[0])), lh, lw))

            def _fake_offgrid(src_v, start, grid_frames, *args, **kwargs):
                return torch.zeros((1, 24, timing.tokens_for_frames(grid_frames), lh, lw))

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_capture_encode),
                mock.patch.object(latent_handover, "offgrid_window_video", side_effect=_fake_offgrid),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=_StubVAE(), audio_vae=object(),
                ).args

            kw = captured["kwargs"]
            for forbidden in ("carried_video", "exit_motion", "continuation_image", "endpoint_images"):
                self.assertNotIn(forbidden, kw)
            notes_text = "\n".join(x for x in out if isinstance(x, str))
            self.assertNotIn("Continuation guide:", notes_text)
            self.assertNotIn("9.50", notes_text)

    def test_ge_fallback_preserves_original_memory_args_slots_and_notes(self):
        import os
        import tempfile
        from unittest import mock

        from comfy.nested_tensor import NestedTensor
        from h3_continuity import conditioning, nodes, store, timeline as rules, timeline_node

        w, h = 64, 64
        lw, lh = w // 16, h // 16
        _, v1, a1 = _make_av_latent(73, h=lh, w=lw, seed=871)
        v1 = torch.full_like(v1, 0.25)
        img1 = torch.full((1, h, w, 3), 0.15, dtype=torch.float32)
        img_last = torch.full((1, h, w, 3), 0.85, dtype=torch.float32)

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "ge_fallback_preserve"
            folder = os.path.join(tmp, seq_name)
            os.makedirs(folder, exist_ok=True)
            doc = {
                "settings": {"width": w, "height": h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                "timeline": {
                    "version": 1,
                    "continuation_guide": "auto",
                    "boxes": [
                        {"id": "b1", "frames": 73, "prompt": "Box 1", "seed": 1, "cut": True, "first": "image1"},
                        {"id": "b2", "frames": 68, "prompt": "Box 2", "seed": 2, "cut": False, "last": "image2", "loop_to_start": True},
                    ],
                },
            }
            parsed_base = rules.parse(json.dumps(doc["timeline"]))
            slots_b1 = rules.box_slots(parsed_base, 0, 39)
            e1 = self._make_entry(
                1, "b1", 73,
                rules.layout_key(parsed_base, 0, 39),
                rules.box_settings(True, slots_b1.mode, w, h, 39, True, "match"),
                context_frames=0, w=w, h=h, mode=slots_b1.mode, exit_motion=0.2, slots=slots_b1,
                images={"image1": img1},
            )
            store.save_segment(folder, e1, v1, a1, None)
            store.save_guide_frame(folder, e1, img1)
            # Omit e2 from disk so ge_active is False and fallback path executes
            store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": [e1], "takes": []})

            # Attach a generative_extend spec on b2 whose prior latent is missing -> triggers fallback
            doc["timeline"]["boxes"][1]["frames"] = 68 + 17
            doc["timeline"]["boxes"][1]["generative_extend"] = {
                "direction": "head",
                "generated_new_frames": 17,
                "previous_rendered_frames": 68,
                "anchor_context_frames": 39,
            }

            captured = {}

            def _capture_encode(box_plan, *args, **kwargs):
                captured["box_plan"] = box_plan
                captured["kwargs"] = dict(kwargs)
                tok = timing.tokens_for_frames(box_plan.generated)
                tks = timing.ticks_for_frames(box_plan.generated)
                return ([["cond", {}]], {"samples": NestedTensor((
                    torch.zeros(1, 24, tok, lh, lw), torch.zeros(1, 32, 2, tks)
                ))})

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(conditioning, "encode", side_effect=_capture_encode),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    name=seq_name, width=w, height=h, context_frames="39", carry_audio=True,
                    ref_image_size="match", timeline=json.dumps(doc["timeline"]),
                    clip=object(), vae=object(), audio_vae=object(),
                    images={"image1": img1, "image2": img_last},
                ).args

            kw = captured["kwargs"]
            # Fallback path must preserve original predecessor carry, endpoint_images["last"], continuation notes, and loop note
            self.assertIn("carried_video", kw)
            self.assertEqual(kw["exit_motion"], 0.2)
            self.assertIn("continuation_image", kw)
            self.assertIn("last", kw.get("endpoint_images") or {})
            notes_text = "\n".join(x for x in out if isinstance(x, str))
            self.assertIn("Generative extend fallback:", notes_text)
            self.assertIn("Continuation guide:", notes_text)
            self.assertIn("Loop to start:", notes_text)


if __name__ == "__main__":
    unittest.main()
