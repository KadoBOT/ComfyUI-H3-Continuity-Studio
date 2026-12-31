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

        # Exact tail extend on b1 followed by continuing b2: parses & computes box_length with zero drop_conflict!
        tail_plan = operations.extend_clip(doc, box_id="b1", direction="tail", delta_frames=10, snap_mode="exact")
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


if __name__ == "__main__":
    unittest.main()
