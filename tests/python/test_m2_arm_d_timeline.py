"""Milestone 2 Task 3 tests: Arm D audio-only latent builder (`latents.build_audio_patch`),
`H3C_Timeline` Arm D dispatch & `check_lazy_status` (Review Focus #2), and
`H3C_ContinuityProtection` passthrough (Review Focus #3)."""

import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    conditioning,
    latents,
    nodes,
    patches,
    protection,
    store,
    timeline_node,
    timing,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded  # noqa: E402
from .test_patch_render_and_carry import (  # noqa: E402
    RATE,
    SIZE,
    FakeAudioVAE,
    FakeCoreNodes,
    FakeVideoVAE,
    RecordingClip,
    _make_latents,
    _write_segment,
)


class M2ArmDTimelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c-m2-arm-d-")
        self.seq_root = os.path.join(self.tmp, "sequences")
        os.makedirs(self.seq_root, exist_ok=True)
        self.folder = os.path.join(self.seq_root, "seq_d")
        os.makedirs(self.folder, exist_ok=True)
        self._patches = [
            mock.patch.object(nodes, "sequences_root", return_value=self.seq_root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        nodes.wait_full_video(self.folder, 15)
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # 1. latents.build_audio_patch: binary masks, cloning, & validation
    # ------------------------------------------------------------------
    def test_build_audio_patch_locks_all_video_and_unmasks_exact_audio_ticks(self):
        v, a = torch.randn(1, 24, 37, 4, 6), torch.randn(1, 32, 2, 207)
        v_orig, a_orig = v.clone(), a.clone()
        out = latents.build_audio_patch(v, a, 65, 142)

        sv, sa = out["samples"].tensors
        vm, am = out["noise_mask"].tensors

        self.assertTrue(torch.equal(sv, v_orig))
        self.assertTrue(torch.equal(sa, a_orig))
        # Returned tensors are clones (mutating output does not mutate caller inputs).
        sv.zero_()
        sa.zero_()
        self.assertTrue(torch.equal(v, v_orig))
        self.assertTrue(torch.equal(a, a_orig))

        self.assertEqual(tuple(vm.shape), (1, 1, 37, 4, 6))
        self.assertEqual(tuple(am.shape), (1, 1, 2, 207))
        self.assertEqual(float(vm.abs().max()), 0.0)
        self.assertEqual((float(am[..., :65].abs().max()), float(am[..., 142:].abs().max())), (0.0, 0.0))
        self.assertEqual((float(am[..., 65:142].min()), float(am[..., 65:142].max())), (1.0, 1.0))
        # Strictly binary: zero fractional mask values anywhere.
        self.assertFalse(bool(((vm > 0.0) & (vm < 1.0)).any()))
        self.assertFalse(bool(((am > 0.0) & (am < 1.0)).any()))

        # Shape and tick validation
        with self.assertRaises(ValueError):
            latents.build_audio_patch(torch.randn(24, 37, 4, 6), a, 65, 142)  # video.ndim != 5
        with self.assertRaises(ValueError):
            latents.build_audio_patch(torch.randn(1, 16, 37, 4, 6), a, 65, 142)  # video.shape[1] != 24
        with self.assertRaises(ValueError):
            latents.build_audio_patch(v, torch.randn(32, 2, 207), 65, 142)  # audio.ndim != 4
        for bad_in, bad_out in ((-1, 10), (10, 10), (20, 10), (0, 208), (True, 10), (0, False)):
            with self.subTest(in_tick=bad_in, out_tick=bad_out):
                with self.assertRaises(ValueError):
                    latents.build_audio_patch(v, a, bad_in, bad_out)

    # ------------------------------------------------------------------
    # 2. Review Focus #3: H3C_ContinuityProtection passthrough on Arm D
    # ------------------------------------------------------------------
    def test_continuity_protection_passes_through_on_arm_d(self):
        seg = nodes.SegmentPlan(
            None, 0, 0, 124, (4, 6), torch.zeros(1, 24, 37, 4, 6), None,
            timeline={"patch": "p1", "patch_kind": "audio_patch", "audio_only": True},
        )
        reason = protection.passthrough_reason(seg)
        self.assertEqual(reason, "Audio-only patch: video tokens are frozen.")

        # Also matches if only audio_only or only patch_kind == "audio_patch" is present
        seg_only_flag = nodes.SegmentPlan(
            None, 0, 0, 124, (4, 6), torch.zeros(1, 24, 37, 4, 6), None,
            timeline={"patch": "p1", "audio_only": True},
        )
        self.assertIn("Audio-only", protection.passthrough_reason(seg_only_flag) or "")

        seg_only_kind = nodes.SegmentPlan(
            None, 0, 0, 124, (4, 6), torch.zeros(1, 24, 37, 4, 6), None,
            timeline={"patch": "p1", "patch_kind": "audio_patch"},
        )
        self.assertIn("Audio-only", protection.passthrough_reason(seg_only_kind) or "")

        # Full H3C_ContinuityProtection.execute passes model/latent/segment through without touching anchors/masks
        v, a = torch.randn(1, 24, 37, 4, 6), torch.randn(1, 32, 2, 207)
        arm_d_latent = latents.build_audio_patch(v, a, 65, 142)
        fake_model = object()
        with mock.patch.object(protection, "load_anchors", side_effect=AssertionError("must pass through")), \
                mock.patch.object(protection, "prepare_latent", side_effect=AssertionError("must pass through")), \
                mock.patch.object(protection, "patch_model", side_effect=AssertionError("must pass through")):
            out = protection.H3C_ContinuityProtection.execute(fake_model, arm_d_latent, seg)
        out_model, out_latent, out_seg, info = out.args
        self.assertIs(out_model, fake_model)
        self.assertIs(out_latent, arm_d_latent)
        self.assertIs(out_seg, seg)
        self.assertIn("Audio-only", info)

    # ------------------------------------------------------------------
    # 3. Review Focus #2: Arm D T2VA dispatch, lazy flags, & CPU rejection
    # ------------------------------------------------------------------
    def test_timeline_dispatches_arm_d_t2va_sets_lazy_flags_and_rejects_cpu_mute(self):
        self.assertIn("audio_patch", timeline_node.H3C_Timeline.PATCH_HANDLERS)
        for key in ("skip_video_decode", "use_raw_audio_vae", "audio_only"):
            self.assertIn(key, nodes.UNSAVED)

        t1 = "2026-11-30T01:00:01"
        t2 = "2026-11-30T01:02:00"
        seg_a_v, seg_a_a = _make_latents(124, pattern=True)
        seg_b_v, seg_b_a = _make_latents(158, pattern=True)  # ctx=39 + rendered=119 -> 47 tok, 263 ticks
        self.assertEqual(seg_b_a.shape[-1], 263)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=seg_a_v, audio_latent=seg_a_a,
        )
        seg_b = _write_segment(
            self.folder, "seg_0002", coded(119, 1, SIZE), 0.3, created=t2, index=2, box_id="b",
            context_frames=39, video_latent=seg_b_v, audio_latent=seg_b_a,
            extra={"carried_from": t1},
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_d", "segments": [seg_a, seg_b], "takes": []})

        patch_aud = {
            "id": "p1",
            "kind": "audio_patch",
            "in_frame": 10,
            "out_frame": 25,
            "audio_mode": "ai_audio_only",
            "prompt": "Sharp thunderclap rolling across the valley.",
            "bypass": False,
            "seed": 4242,
        }
        doc = document(
            [
                box("a", 124, "A.", cut=True),
                box("b", 119, "B continues.", cut=False, patches=[patch_aud]),
                box("c", 90, "C cut.", cut=True),
            ],
            requires=[patches.FEATURE],
            bridges=[{"before": "c", "frames": 12, "prompt": "Transition."}],
        )
        doc["render_patch"] = "p1"
        doc["render_seed"] = 9001
        doc["defer_full_video"] = True

        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        fake_audio_vae = FakeAudioVAE()
        clip = RecordingClip()
        ext_vid = torch.ones(22, SIZE, SIZE, 3)

        # 1a. With audio_vae connected -> T2VA (no ref_videos), exact ticks [81:107], use_raw_audio_vae=True
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=clip,
                vae=fake_vae,
                audio_vae=fake_audio_vae,
                name="seq_d",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
                videos={"video1": ext_vid},
            )
        pos, neg, latent, segment, seed, prompt, info = out.args

        # T2VA via MiniMaxH3ImageToVideo ONLY (zero MiniMaxH3ReferenceToVideo / zero <Video 1> ref)
        self.assertEqual(len(fake_core.i2v_calls), 1)
        self.assertEqual(len(fake_core.ref2v_calls), 0)
        self.assertEqual(fake_core.i2v_calls[0]["length"], 158)
        self.assertEqual(fake_core.i2v_calls[0]["prompt"], "Sharp thunderclap rolling across the valley.")
        self.assertEqual(prompt, "Sharp thunderclap rolling across the valley.")
        self.assertEqual(seed, 9001)
        self.assertEqual(fake_vae.encode_calls, 0)
        self.assertEqual(fake_vae.decode_calls, 0)

        # Continuing clip Review Focus #2: ctx=39 + [10, 25) -> ticks [81:107]
        sv, sa = latent["samples"].tensors
        vm, am = latent["noise_mask"].tensors
        self.assertTrue(torch.equal(sv, seg_b_v))
        self.assertTrue(torch.equal(sa, seg_b_a))
        self.assertEqual(float(vm.abs().max()), 0.0)
        self.assertEqual((float(am[..., :81].abs().max()), float(am[..., 107:].abs().max())), (0.0, 0.0))
        self.assertEqual((float(am[..., 81:107].min()), float(am[..., 81:107].max())), (1.0, 1.0))
        self.assertFalse(bool(((vm > 0.0) & (vm < 1.0)).any()))
        self.assertFalse(bool(((am > 0.0) & (am < 1.0)).any()))

        # SegmentPlan fields, lazy flags, audio_vae stash, restack & bridge_splicer
        self.assertTrue(torch.equal(segment.carried_video, seg_b_v))
        self.assertIsNone(segment.carried_audio)
        self.assertEqual(segment.context_frames, 39)
        self.assertEqual(segment.frames, 158)
        self.assertIs(segment.audio_vae, fake_audio_vae)
        self.assertIs(segment.get("audio_vae"), fake_audio_vae)
        self.assertEqual(segment.protection_source, {"status": "skip", "reason": "Audio-only patch"})
        self.assertIsNotNone(segment.restack)
        self.assertIsNotNone(segment.bridge_splicer)
        self.assertTrue(segment.get("skip_video_decode"))
        self.assertTrue(segment.get("use_raw_audio_vae"))
        self.assertTrue(segment.get("audio_only"))
        self.assertTrue(segment.get("defer_full_video"))
        self.assertEqual(segment.get("base_take"), t2)
        self.assertEqual(segment.timeline["patch"], "p1")
        self.assertEqual(segment.timeline["box"], "b")
        self.assertEqual(segment.timeline["patch_kind"], "audio_patch")
        self.assertEqual(segment.timeline["audio_mode"], "ai_audio_only")
        self.assertEqual((segment.timeline["in_frame"], segment.timeline["out_frame"]), (10, 25))
        self.assertEqual((segment.timeline["in_tick"], segment.timeline["out_tick"]), (81, 107))
        self.assertEqual((segment.timeline["rel_in_tick"], segment.timeline["rel_out_tick"]), (81, 107))
        self.assertEqual(segment.timeline["output_start_l"], 0)
        self.assertEqual(segment.timeline["seed"], 9001)
        self.assertEqual(segment.timeline["audio_window"]["in_tick"], 81)
        self.assertEqual(segment.timeline["audio_window"]["out_tick"], 107)
        self.assertEqual(segment.timeline["audio_window"]["context_frames"], 39)
        self.assertTrue(segment.timeline["audio_window"]["is_full_clip"])
        # Lazy SaveSegment requests nothing when audio_vae is stashed
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                segment, latent, 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            [],
        )
        # H3C_ContinuityProtection passes through cleanly on returned Arm D segment
        prot_out = protection.H3C_ContinuityProtection.execute(object(), latent, segment)
        self.assertIn("Audio-only", prot_out.args[3])

        # 1b. Without audio_vae connected -> use_raw_audio_vae=False, lazy SaveSegment requests ONLY ["audio"]
        doc_no_avae = dict(doc)
        doc_no_avae.pop("render_seed", None)
        fake_core2 = FakeCoreNodes()
        with mock.patch.object(conditioning, "_core", return_value=fake_core2):
            out2 = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                audio_vae=None,
                name="seq_d",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_no_avae),
            )
        seg2 = out2.args[3]
        self.assertEqual(out2.args[4], 4242)  # falls back to patch["seed"]
        self.assertIsNone(seg2.audio_vae)
        self.assertTrue(seg2.get("skip_video_decode"))
        self.assertFalse(seg2.get("use_raw_audio_vae"))
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                seg2, out2.args[2], 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            ["audio"],
        )

        # 2. Queuing CPU mute / duck patches or blank prompts raises clear ValueErrors
        for bad_id, bad_patch, pattern in (
            ("p_mute", {"id": "p_mute", "kind": "audio_patch", "in_frame": 10, "out_frame": 25, "audio_mode": "mute"}, r"mute|CPU"),
            ("p_duck", {"id": "p_duck", "kind": "audio_patch", "in_frame": 10, "out_frame": 25, "audio_mode": "duck", "gain_db": -12.0}, r"duck|CPU"),
            ("p_blank", {"id": "p_blank", "kind": "audio_patch", "in_frame": 10, "out_frame": 25, "audio_mode": "ai_audio_only", "prompt": "   "}, r"prompt"),
        ):
            with self.subTest(bad_id=bad_id):
                bad_doc = document(
                    [box("a", 124, "A.", cut=True), box("b", 119, "B.", cut=False, patches=[bad_patch])],
                    requires=[patches.FEATURE],
                )
                bad_doc["render_patch"] = bad_id
                with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
                    with self.assertRaisesRegex(ValueError, pattern):
                        timeline_node.H3C_Timeline.execute(
                            clip=RecordingClip(),
                            vae=FakeVideoVAE(),
                            name="seq_d",
                            width=SIZE,
                            height=SIZE,
                            context_frames=39,
                            carry_audio=True,
                            timeline=json.dumps(bad_doc),
                        )

    # ------------------------------------------------------------------
    # 4. @audioN mention -> MiniMaxH3ReferenceToVideo (ref_videos=None)
    #    + H3C_Timeline.check_lazy_status never loads images/videos on audio_patch
    # ------------------------------------------------------------------
    def test_arm_d_audio_ref_uses_ref2va_without_ref_videos_and_lazy_status_skips_images_videos(self):
        t1 = "2026-11-30T01:00:01"
        base_v, base_a = _make_latents(124, pattern=True)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_d", "segments": [seg_a], "takes": []})

        # check_lazy_status: T2VA audio_patch requests NOTHING (never images/videos/video_audios)
        p_t2va = {
            "id": "p_t2va",
            "kind": "audio_patch",
            "in_frame": 39,
            "out_frame": 85,
            "audio_mode": "ai_audio_only",
            "prompt": "Raindrops tapping on glass near @image1 and @video1.",
            "bypass": False,
        }
        doc_t2va = document(
            [box("a", 124, "Uses @image1 and @video1.", cut=True, patches=[p_t2va])],
            requires=[patches.FEATURE],
        )
        doc_t2va["render_patch"] = "p_t2va"
        needed_t2va = timeline_node.H3C_Timeline.check_lazy_status(
            timeline=json.dumps(doc_t2va),
            images={"image1": (None, "images.image1")},
            audios={"audio1": (None, "audios.audio1")},
            videos={"video1": (None, "videos.video1")},
            video_audios={"video_audio1": (None, "video_audios.video_audio1")},
        )
        self.assertEqual(needed_t2va, [])

        # check_lazy_status: audio_patch with @audio1 requests ONLY audios.audio1 (still never images/videos)
        p_ref = {
            "id": "p_ref",
            "kind": "audio_patch",
            "in_frame": 39,
            "out_frame": 85,
            "audio_mode": "ai_audio_only",
            "prompt": "Speak with @audio1 timber over gentle wind.",
            "bypass": False,
        }
        doc_ref = document(
            [box("a", 124, "Uses @image1 and @video1.", cut=True, patches=[p_ref])],
            requires=[patches.FEATURE],
        )
        doc_ref["render_patch"] = "p_ref"
        needed_ref = timeline_node.H3C_Timeline.check_lazy_status(
            timeline=json.dumps(doc_ref),
            images={"image1": (None, "images.image1")},
            audios={"audio1": (None, "audios.audio1"), "audio2": (None, "audios.audio2")},
            videos={"video1": (None, "videos.video1")},
            video_audios={"video_audio1": (None, "video_audios.video_audio1")},
        )
        self.assertEqual(needed_ref, ["audios.audio1"])

        # Execute with @audio1 -> MiniMaxH3ReferenceToVideo with ref_videos=None, ref_images=None, ref_audios={"ref_audio_1": ...}
        fake_audio = {"waveform": torch.zeros(1, 2, 16000), "sample_rate": 16000}
        fake_core = FakeCoreNodes()
        fake_audio_vae = FakeAudioVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                audio_vae=fake_audio_vae,
                name="seq_d",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_ref),
                audios={"audio1": fake_audio},
                videos={"video1": torch.ones(22, SIZE, SIZE, 3)},
            )
        self.assertEqual(len(fake_core.i2v_calls), 0)
        self.assertEqual(len(fake_core.ref2v_calls), 1)
        call = fake_core.ref2v_calls[0]
        self.assertIsNone(call["ref_videos"])
        self.assertIsNone(call["ref_images"])
        self.assertIsNone(call["ref_video_audios"])
        self.assertEqual(call["ref_audios"], {"ref_audio_1": fake_audio})
        self.assertEqual(call["prompt"], "Speak with <Audio 1> timber over gentle wind.")
        self.assertEqual(out.args[5], "Speak with <Audio 1> timber over gentle wind.")

        # Unconnected @audio1 raises clear ValueError
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            with self.assertRaisesRegex(ValueError, r"audio1.*not connected"):
                timeline_node.H3C_Timeline.execute(
                    clip=RecordingClip(),
                    vae=FakeVideoVAE(),
                    name="seq_d",
                    width=SIZE,
                    height=SIZE,
                    context_frames=39,
                    carry_audio=True,
                    timeline=json.dumps(doc_ref),
                )

    # ------------------------------------------------------------------
    # 5. Windowed >362f clip (zero VAE re-encode) & archived source_take
    # ------------------------------------------------------------------
    def test_arm_d_windowed_over_362f_and_archived_source_take(self):
        # Part A: >362f continuing clip (ctx=39, rendered=459, total=498, T_a=830)
        t_long = "2026-11-30T01:05:00"
        long_v, long_a = _make_latents(498, pattern=True)
        seg_long = _write_segment(
            self.folder, "seg_0001", coded(459, 0, SIZE), 0.2, created=t_long, index=1, box_id="a",
            context_frames=39, video_latent=long_v, audio_latent=long_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_d", "segments": [seg_long], "takes": []})

        p_long = {
            "id": "p_long",
            "kind": "audio_patch",
            "in_frame": 161,
            "out_frame": 201,
            "audio_mode": "ai_audio_only",
            "prompt": "Distant siren wailing.",
            "bypass": False,
        }
        doc_long = document(
            [box("a", 459, "Long clip.", cut=True, patches=[p_long])],
            requires=[patches.FEATURE],
            max_frames=498,
        )
        doc_long["render_patch"] = "p_long"

        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                audio_vae=FakeAudioVAE(),
                name="seq_d",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_long),
            )
        _, _, latent_w, seg_w, _, _, _ = out.args
        self.assertEqual(fake_vae.encode_calls, 0)
        self.assertEqual(fake_vae.decode_calls, 0)
        aw = seg_w.timeline["audio_window"]
        self.assertFalse(aw["is_full_clip"])
        self.assertEqual(aw["output_start_l"] % 17, 0)
        self.assertEqual(aw["context_frames"], 39)
        self.assertLessEqual(aw["run_frames"], 362)
        self.assertEqual(seg_w.frames, aw["run_frames"])
        self.assertEqual(seg_w.context_frames, 39)
        self.assertEqual(fake_core.i2v_calls[0]["length"], aw["run_frames"])
        vm, am = latent_w["noise_mask"].tensors
        self.assertEqual(float(vm.abs().max()), 0.0)
        r0, r1 = aw["rel_in_tick"], aw["rel_out_tick"]
        self.assertEqual((float(am[..., :r0].abs().max()), float(am[..., r1:].abs().max())), (0.0, 0.0))
        self.assertEqual((float(am[..., r0:r1].min()), float(am[..., r0:r1].max())), (1.0, 1.0))

        # Part B: archived source_take resolved cleanly from takes/ (never newer active seg_0001)
        t_arch = "2026-11-30T01:00:01"
        t_new = "2026-11-30T01:10:00"
        arch_v, arch_a = _make_latents(124, fill_v=0.11, fill_a=0.22)
        _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t_arch, index=1, box_id="a",
            video_latent=arch_v, audio_latent=arch_a,
        )
        now = datetime.datetime(2026, 11, 30, 1, 9, 0)
        rel_arch = store.move_take(self.folder, "seg_0001", now)
        new_v, new_a = _make_latents(124, fill_v=0.88, fill_a=0.99)
        seg_new = _write_segment(
            self.folder, "seg_0001", coded(124, 1, SIZE), 0.9, created=t_new, index=1, box_id="a",
            video_latent=new_v, audio_latent=new_a,
        )
        store.write_manifest(
            self.folder,
            {
                "version": 1,
                "name": "seq_d",
                "segments": [seg_new],
                "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_arch}],
            },
        )
        p_arch = {
            "id": "p_arch",
            "kind": "audio_patch",
            "in_frame": 39,
            "out_frame": 85,
            "audio_mode": "ai_audio_only",
            "prompt": "Soft footsteps on gravel.",
            "bypass": False,
        }
        doc_arch = document(
            [
                box("a", 124, "Left.", cut=True, trim_out=60),
                box("a_r", 124, "Right.", cut=True, trim_in=60, trim_out=124,
                    source_take=t_arch, source_box="a", patches=[p_arch]),
            ],
            requires=[patches.FEATURE],
        )
        doc_arch["render_patch"] = "p_arch"
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            out_a = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                audio_vae=FakeAudioVAE(),
                name="seq_d",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_arch),
            )
        _, _, lat_a, seg_a_out, _, _, _ = out_a.args
        sv_a, sa_a = lat_a["samples"].tensors
        self.assertEqual(seg_a_out.get("base_take"), t_arch)
        self.assertTrue(torch.equal(sv_a, arch_v))
        self.assertTrue(torch.equal(sa_a, arch_a))

    # ------------------------------------------------------------------
    # Final Review I2: voice_clips mentioned solely in audio_patch prompt
    # ------------------------------------------------------------------
    def test_final_review_i2_audio_patch_loads_patch_only_voice_clip_and_requires_audio_vae(self):
        import folder_paths
        from h3_continuity import audio_tracks

        t1 = "2026-11-30T02:00:01"
        base_v, base_a = _make_latents(124, fill_v=0.3, fill_a=0.4)
        base_entry = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_d", "segments": [base_entry], "takes": []})

        input_dir = os.path.join(self.tmp, "input")
        os.makedirs(os.path.join(input_dir, "voices"), exist_ok=True)
        voice_path = os.path.join(input_dir, "voices", "narrator.wav")
        with open(voice_path, "wb") as fh:
            fh.write(b"RIFF")

        p_aud = {
            "id": "p_voice_only",
            "kind": "audio_patch",
            "in_frame": 20,
            "out_frame": 60,
            "audio_mode": "ai_audio_only",
            "prompt": "Voice of @audio4 whispers <d>[English] Watch the door.</d>",
            "bypass": False,
        }
        # Parent box intentionally does NOT mention @audio4!
        doc = document(
            [box("a", 124, "Silent hallway.", cut=True, patches=[p_aud])],
            requires=[patches.FEATURE],
            voice_clips=[{"slot": "audio4", "title": "Narrator", "file": {"filename": "narrator.wav", "subfolder": "voices", "type": "input"}}],
        )
        doc["render_patch"] = "p_voice_only"
        fake_voice = {"waveform": torch.zeros(1, 2, 1600), "sample_rate": 32000}
        fake_core = FakeCoreNodes()

        with mock.patch.object(folder_paths, "get_directory_by_type", side_effect=lambda t: input_dir), \
                mock.patch.object(audio_tracks, "read", return_value=fake_voice), \
                mock.patch.object(conditioning, "_core", return_value=fake_core):
            with self.assertRaisesRegex(ValueError, "audio VAE"):
                timeline_node.H3C_Timeline.execute(
                    clip=RecordingClip(), vae=FakeVideoVAE(), audio_vae=None, name="seq_d",
                    width=SIZE, height=SIZE, context_frames=39, carry_audio=True, timeline=json.dumps(doc),
                )
            out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(), vae=FakeVideoVAE(), audio_vae=FakeAudioVAE(), name="seq_d",
                width=SIZE, height=SIZE, context_frames=39, carry_audio=True, timeline=json.dumps(doc),
            )
        _, _, _, _, _, prompt, _ = out.args
        self.assertEqual(prompt, "Voice of <Audio 1> whispers <d>[English] Watch the door.</d>")
        self.assertEqual(len(fake_core.ref2v_calls), 1)
        self.assertEqual(list(fake_core.ref2v_calls[0]["ref_audios"].keys()), ["ref_audio_1"])


if __name__ == "__main__":
    unittest.main()
