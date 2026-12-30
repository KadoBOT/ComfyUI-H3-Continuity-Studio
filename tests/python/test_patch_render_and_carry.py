"""Milestone 1 Task 5 tests: Arm A visual chunk edit engine, Review Focus #5 (@chunk prompt shifting),
H3C_ContinuityProtection on chunk patches, B2 tail-continuation carry & reversible soft seam_warnings,
plus check_lazy_status and slice_videos hardening."""

import copy
import datetime
import json
import math
import os
import shutil
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.nested_tensor  # noqa: E402
from comfy_api.latest import io  # noqa: E402
from h3_continuity import (  # noqa: E402
    box_checks,
    bridges,
    conditioning,
    latents,
    media,
    nodes,
    patches,
    protection,
    stacks,
    store,
    timeline as rules,
    timeline_node,
    timing,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded, label  # noqa: E402

RATE = 8000
SIZE = 64


def _make_latents(frames, fill_v=0.25, fill_a=0.1, h=4, w=4, pattern=False):
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    if pattern:
        video = torch.arange(1 * 24 * tokens * h * w, dtype=torch.float32).reshape(1, 24, tokens, h, w) / 1000.0
        audio = torch.arange(1 * 32 * 2 * ticks, dtype=torch.float32).reshape(1, 32, 2, ticks) / 1000.0
    else:
        video = torch.full((1, 24, tokens, h, w), float(fill_v), dtype=torch.float32)
        audio = torch.full((1, 32, 2, ticks), float(fill_a), dtype=torch.float32)
    return video, audio


def _av_latent(video, audio):
    return {"samples": comfy.nested_tensor.NestedTensor((video, audio))}


def _write_segment(
    folder,
    stem,
    images,
    audio_level,
    *,
    created,
    index=None,
    box_id=None,
    patch_id=None,
    base_take=None,
    context_frames=0,
    played=None,
    video_latent=None,
    audio_latent=None,
    extra=None,
    timeline_extra=None,
):
    frame_count = images.shape[0]
    total_frames = context_frames + (frame_count if played is None else max(frame_count, played))
    grid_total = total_frames
    if grid_total < 5 or (grid_total - 5) % 17 != 0:
        grid_total = 5 + 17 * max(0, (grid_total - 5 + 16) // 17)
    if video_latent is None or audio_latent is None:
        v_lat, a_lat = _make_latents(grid_total, fill_v=0.2, fill_a=audio_level, pattern=True)
        if video_latent is None:
            video_latent = v_lat
        if audio_latent is None:
            audio_latent = a_lat
    waveform = torch.full((2, timing.sample_at_frame(grid_total, RATE)), float(audio_level), dtype=torch.float32)
    tl = dict(timeline_extra or {})
    if box_id is not None:
        tl["box"] = box_id
    if patch_id is not None:
        tl["patch"] = patch_id
    if base_take is not None:
        tl["base_take"] = base_take
    entry = {
        "stem": stem,
        "frames": grid_total,
        "context_frames": context_frames,
        "latent_width": video_latent.shape[4] * 16,
        "latent_height": video_latent.shape[3] * 16,
        "audio_sample_rate": RATE,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": frame_count,
            "fps": 24,
            "width": images.shape[2],
            "height": images.shape[1],
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": tl,
    }
    if index is not None:
        entry["index"] = index
    if patch_id is not None:
        entry["patch"] = patch_id
        entry["box"] = box_id
    if base_take is not None:
        entry["base_take"] = base_take
    if played is not None or grid_total > context_frames + frame_count:
        entry["played"] = frame_count if played is None else played
    if extra:
        entry.update(extra)
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, 24, 16)
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_latent, audio_latent, waveform)
    return entry


class FakeVideoVAE:
    def __init__(self, fill=0.77):
        self.fill = fill
        self.encode_calls = 0
        self.decode_calls = 0

    def encode(self, pixels):
        self.encode_calls += 1
        frames = int(pixels.shape[0])
        tokens = 1 if frames == 1 else timing.tokens_for_frames(frames)
        h = pixels.shape[1] // 16
        w = pixels.shape[2] // 16
        return torch.full((1, 24, tokens, h, w), self.fill, dtype=torch.float32)

    def decode(self, video_latent):
        self.decode_calls += 1
        frames = timing.frames_for_tokens(video_latent.shape[2])
        h = video_latent.shape[3] * 16
        w = video_latent.shape[4] * 16
        return torch.full((1, frames, h, w, 3), 0.5, dtype=torch.float32)


class FakeAudioVAE:
    audio_sample_rate = RATE

    def __init__(self, fill=0.66):
        self.fill = fill
        self.encode_calls = 0

    def encode(self, wave_blc):
        self.encode_calls += 1
        samples = int(wave_blc.shape[1])
        ticks = max(1, round(samples * timing.AUDIO_TICKS_PER_SECOND / self.audio_sample_rate))
        return torch.full((1, 32, 2, ticks), self.fill, dtype=torch.float32)


class RecordingClip:
    def __init__(self):
        self.calls = []

    def tokenize(self, prompt, minimax_ref_items=None, images=None):
        self.calls.append({"prompt": prompt, "ref_items": list(minimax_ref_items or []), "images": list(images or [])})
        return {"prompt": prompt, "ref_items": list(minimax_ref_items or [])}

    def encode_from_tokens_scheduled(self, tokens):
        return [[torch.zeros(1, 4, 8), {"minimax_token_tags": torch.ones(4, dtype=torch.long)}]]


class FakeCoreNodes:
    """Deterministic lightweight stand-in for comfy_extras.nodes_minimax_h3."""

    def __init__(self):
        self.ref2v_calls = []
        self.i2v_calls = []
        self.guide_calls = []

        outer = self

        class MiniMaxH3ReferenceToVideo:
            @classmethod
            def execute(
                cls,
                clip,
                prompt,
                width,
                height,
                length,
                ref_image_size="match",
                vae=None,
                audio_vae=None,
                ref_images=None,
                ref_videos=None,
                ref_video_audios=None,
                ref_audios=None,
            ):
                ref_items = []
                ref_blocks = []
                for img in (ref_images or {}).values():
                    if img is None:
                        continue
                    ref_items.append({"type": "image", "data": img[:1]})
                    ref_blocks.append({"kind": "image", "latent_h": height // 16, "latent_w": width // 16,
                                       "latent": torch.zeros(1, 24, 1, height // 16, width // 16)})
                rva = ref_video_audios or {}
                for name, vid in (ref_videos or {}).items():
                    if vid is None:
                        continue
                    snd = rva.get("ref_video_audio_" + name.rsplit("_", 1)[-1])
                    if snd is not None:
                        ref_items.append({"type": "audio"})
                    ref_items.append({"type": "video", "data": vid[::12], "timestamps": [0.0]})
                    ref_blocks.append({
                        "kind": "video_audio" if snd is not None else "video",
                        "external_name": name,
                        "latent_t": 2,
                        "latent_h": height // 16,
                        "latent_w": width // 16,
                        "ref_audio_t": 5 if snd is not None else 0,
                        "latent": torch.ones(1, 24, 2, height // 16, width // 16),
                        "audio_latent": None,
                    })
                for aud in (ref_audios or {}).values():
                    if aud is None:
                        continue
                    ref_items.append({"type": "audio"})
                    ref_blocks.append({"kind": "audio", "ref_audio_t": 5, "audio_latent": None})
                tokens = clip.tokenize(prompt, minimax_ref_items=ref_items)
                cond = clip.encode_from_tokens_scheduled(tokens)
                if ref_blocks:
                    cond = [[emb, {**meta, "minimax_refs": list(ref_blocks)}] for emb, meta in cond]
                v_lat, a_lat = _make_latents(length, fill_v=0.0, fill_a=0.0, h=height // 16, w=width // 16)
                latent = _av_latent(v_lat, a_lat)
                outer.ref2v_calls.append({
                    "prompt": prompt,
                    "length": length,
                    "ref_images": ref_images,
                    "ref_videos": ref_videos,
                    "ref_video_audios": ref_video_audios,
                    "ref_audios": ref_audios,
                })
                return io.NodeOutput(cond, latent)

        class MiniMaxH3ImageToVideo:
            @classmethod
            def execute(cls, clip, vae, prompt, width, height, length, first_frame=None, last_frame=None):
                tokens = clip.tokenize(prompt, images=[])
                cond = clip.encode_from_tokens_scheduled(tokens)
                v_lat, a_lat = _make_latents(length, fill_v=0.0, fill_a=0.0, h=height // 16, w=width // 16)
                latent = _av_latent(v_lat, a_lat)
                outer.i2v_calls.append({"prompt": prompt, "length": length})
                return io.NodeOutput(cond, latent)

        class MiniMaxH3AddGuide:
            @classmethod
            def execute(cls, positive, latent, frame_idx, vae=None, audio_vae=None, image=None, audio=None):
                outer.guide_calls.append({"frame_idx": frame_idx, "image": image.clone() if image is not None else None})
                out = []
                for emb, meta in positive:
                    kfs = list(meta.get("minimax_keyframes", []))
                    kfs.append({"resolved_frame_index": frame_idx, "image": image})
                    out.append([emb, {**meta, "minimax_keyframes": kfs}])
                return io.NodeOutput(out)

        self.MiniMaxH3ReferenceToVideo = MiniMaxH3ReferenceToVideo
        self.MiniMaxH3ImageToVideo = MiniMaxH3ImageToVideo
        self.MiniMaxH3AddGuide = MiniMaxH3AddGuide


class PatchRenderAndCarryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c-patch-render-")
        self.seq_root = os.path.join(self.tmp, "sequences")
        os.makedirs(self.seq_root, exist_ok=True)
        self.folder = os.path.join(self.seq_root, "seq_p")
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
    # 1. Review Focus #5: @chunk prompt shifting & silent @video1 alias
    # ------------------------------------------------------------------
    def test_review_focus_5_resolve_chunk_prompt_shifting_alias_and_loosen(self):
        # External video1 connected -> @chunk => <Video 1>, @video1 => <Video 2>
        prompt, tags = rules.resolve_chunk_prompt("Match @chunk lighting with @video1 camera", ["video1"])
        self.assertEqual(prompt, "Match <Video 1> lighting with <Video 2> camera")
        self.assertEqual(tags["chunk"], "<Video 1>")
        self.assertEqual(tags["video1"], "<Video 2>")

        # Two external videos connected -> shifted to <Video 2> and <Video 3>
        prompt2, tags2 = rules.resolve_chunk_prompt("Use @chunk with @video1 and @video2", ["video1", "video2"])
        self.assertEqual(prompt2, "Use <Video 1> with <Video 2> and <Video 3>")
        self.assertEqual(tags2, {"chunk": "<Video 1>", "video1": "<Video 2>", "video2": "<Video 3>"})

        # Three external videos used alongside @chunk -> clear slot-cap error
        with self.assertRaisesRegex(ValueError, r"2 external|at most 3|slot"):
            rules.resolve_chunk_prompt(
                "Blend @chunk with @video1, @video2 and @video3",
                ["video1", "video2", "video3"],
            )

        # Zero external videos connected -> silent @video1 alias to <Video 1>
        alias_prompt, alias_tags = rules.resolve_chunk_prompt("Keep @video1 sweater", [])
        self.assertEqual(alias_prompt, "Keep <Video 1> sweater")
        self.assertEqual(alias_tags["chunk"], "<Video 1>")
        self.assertEqual(alias_tags["video1"], "<Video 1>")

        # External video1 connected -> NO silent alias; @video1 shifts to <Video 2>
        no_alias_prompt, no_alias_tags = rules.resolve_chunk_prompt("Keep @video1 sweater", ["video1"])
        self.assertEqual(no_alias_prompt, "Keep <Video 2> sweater")
        self.assertEqual(no_alias_tags["chunk"], "<Video 1>")
        self.assertEqual(no_alias_tags["video1"], "<Video 2>")

        # loosen_ref=True -> @chunk omitted, NO <Video 1> ref injected
        loose_prompt, loose_tags = rules.resolve_chunk_prompt("Keep @chunk sweater", [], loosen_ref=True)
        self.assertNotIn("@chunk", loose_prompt)
        self.assertNotIn("<Video 1>", loose_prompt)
        self.assertEqual(loose_prompt, "Keep sweater")
        self.assertEqual(loose_tags, {})

        # loosen_ref=True with external video1 -> @chunk omitted, @video1 stays <Video 1> unshifted
        loose_ext_prompt, loose_ext_tags = rules.resolve_chunk_prompt(
            "Match @chunk lighting with @video1 camera",
            ["video1"],
            loosen_ref=True,
        )
        self.assertEqual(loose_ext_prompt, "Match lighting with <Video 1> camera")
        self.assertEqual(loose_ext_tags, {"video1": "<Video 1>"})

        # loosen_ref=True with 3 external videos -> allowed (all 3 fit without @chunk)
        loose3_prompt, loose3_tags = rules.resolve_chunk_prompt(
            "Combine @video1, @video2 and @video3",
            ["video1", "video2", "video3"],
            loosen_ref=True,
        )
        self.assertEqual(loose3_prompt, "Combine <Video 1>, <Video 2> and <Video 3>")
        self.assertEqual(loose3_tags, {"video1": "<Video 1>", "video2": "<Video 2>", "video3": "<Video 3>"})

    # ------------------------------------------------------------------
    # 2. Conditioning: @chunk <Video 1> zero-VAE latent + shifted external videos
    # ------------------------------------------------------------------
    def test_conditioning_injects_chunk_as_video_1_before_shifted_external_ref(self):
        t1 = "2026-11-30T01:00:01"
        base_entry = _write_segment(self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [base_entry], "takes": []})

        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        clip = RecordingClip()
        ext_img = torch.zeros(1, SIZE, SIZE, 3)
        ext_vid = torch.ones(22, SIZE, SIZE, 3)

        win = patches.compute_window(124, 0, 39, 85, "keep_ending")
        self.assertEqual(win.ref_start_l % 17, 0)

        with mock.patch.object(conditioning, "_core", return_value=fake_core), \
                mock.patch.object(store, "load_video_window", wraps=store.load_video_window) as load_win:
            chunk_ref = conditioning.load_chunk_reference(self.folder, base_entry, win, fake_vae)
            self.assertEqual(load_win.call_count, 1)
            self.assertEqual(fake_vae.encode_calls, 0)
            self.assertEqual(fake_vae.decode_calls, 1)

            slots = rules.Slots(
                "ref2va",
                ["image1", "video1"],
                [],
                "",
                "",
                {"image1": "<Picture 1>", "chunk": "<Video 1>", "video1": "<Video 2>"},
            )
            positive, latent = conditioning.encode_chunk(
                "Match <Picture 1> and <Video 1> lighting with <Video 2> camera",
                124,
                slots,
                clip,
                fake_vae,
                None,
                SIZE,
                SIZE,
                "match",
                {"image1": ext_img, "video1": ext_vid},
                {},
                chunk_ref=chunk_ref,
            )

        # In tokenizer ref_items: image first (<Picture 1>), then @chunk (<Video 1>), then external video (<Video 2>)
        ref_items = clip.calls[0]["ref_items"]
        self.assertEqual([item["type"] for item in ref_items], ["image", "video", "video"])
        # In DiT minimax_refs: image first, then @chunk (no external_name), then external ref_video_1
        refs = positive[0][1]["minimax_refs"]
        self.assertEqual([r["kind"] for r in refs], ["image", "video", "video"])
        self.assertNotIn("external_name", refs[1])
        self.assertEqual(refs[2].get("external_name"), "ref_video_1")
        self.assertEqual(refs[1]["latent"].shape[2], timing.tokens_for_frames(win.ref_frames))

    # ------------------------------------------------------------------
    # 3. Arm A Keep Ending vs Edit & Continue to End binary masks (ZERO fractional!)
    # ------------------------------------------------------------------
    def test_arm_a_keep_ending_and_continue_to_end_exact_binary_masks(self):
        t1 = "2026-11-30T01:00:01"
        base_v, base_a = _make_latents(124, pattern=True)
        base_entry = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [base_entry], "takes": []})

        def run_patch(exit_mode, *, ref_mode="video_ref", render_seed=None, defer_full_video=False, videos=None):
            patch_obj = {
                "id": "p1",
                "kind": "ai_chunk",
                "in_frame": 39,
                "out_frame": 85,
                "exit_mode": exit_mode,
                "prompt": "Keep @chunk kitchen; change sweater to red wool.",
                "audio_mode": "keep_original",
                "ref_mode": ref_mode,
                "fade_in": 0,
                "fade_out": 4 if exit_mode == "keep_ending" else 0,
                "bypass": False,
                "seed": 777,
                "seed_mode": "fixed",
            }
            doc = document(
                [box("a", 124, "Kitchen.", cut=True, patches=[patch_obj])],
                requires=[patches.FEATURE],
            )
            doc["render_patch"] = "p1"
            if render_seed is not None:
                doc["render_seed"] = render_seed
            if defer_full_video:
                doc["defer_full_video"] = True
            fake_core = FakeCoreNodes()
            fake_vae = FakeVideoVAE()
            clip = RecordingClip()
            with mock.patch.object(conditioning, "_core", return_value=fake_core):
                out = timeline_node.H3C_Timeline.execute(
                    clip=clip,
                    vae=fake_vae,
                    name="seq_p",
                    width=SIZE,
                    height=SIZE,
                    context_frames=39,
                    carry_audio=True,
                    timeline=json.dumps(doc),
                    videos=videos,
                )
            return out, fake_core, fake_vae, clip

        # Keep Ending on 124f clip (<= 362f): full 124f output, [0:12]=0, [12:25]=1.0, [25:37]=0
        out_keep, core_keep, vae_keep, _ = run_patch("keep_ending", render_seed=999, defer_full_video=True)
        pos, neg, latent, segment, seed, prompt, info = out_keep.args
        video, audio = latents.split_h3_latent(latent, "test")
        vm, am = latent["noise_mask"].tensors

        self.assertEqual(video.shape[2], 37)  # 124f full clip
        self.assertEqual(seed, 999)
        self.assertEqual(prompt, "Keep <Video 1> kitchen; change sweater to red wool.")
        self.assertTrue(bool((vm[:, :, :12] == 0.0).all()))
        self.assertTrue(bool((vm[:, :, 12:25] == 1.0).all()))
        self.assertTrue(bool((vm[:, :, 25:37] == 0.0).all()))
        # ZERO fractional mask values anywhere!
        self.assertFalse(bool(((vm > 0.0) & (vm < 1.0)).any()))
        self.assertFalse(bool(((am > 0.0) & (am < 1.0)).any()))
        self.assertTrue(bool((am[..., :65] == 0.0).all()))
        self.assertTrue(bool((am[..., 65:142] == 1.0).all()))
        self.assertTrue(bool((am[..., 142:207] == 0.0).all()))
        self.assertTrue(torch.equal(video[:, :, :12], base_v[:, :, :12]))
        self.assertTrue(torch.equal(video[:, :, 25:37], base_v[:, :, 25:37]))
        self.assertEqual(segment.context_frames, 0)
        self.assertEqual(segment.get("base_take"), t1)
        self.assertTrue(segment.get("defer_full_video"))
        self.assertIsNotNone(segment.get("patch_window"))
        self.assertEqual(vae_keep.encode_calls, 0)
        self.assertEqual(len(core_keep.ref2v_calls), 1)

        # Edit & Continue to End: [0:12]=0, [12:37]=1.0, no suffix pin
        out_cont, _, _, _ = run_patch("continue_to_end")
        _, _, latent_c, seg_c, seed_c, _, _ = out_cont.args
        vm_c, am_c = latent_c["noise_mask"].tensors
        self.assertEqual(seed_c, 777)
        self.assertTrue(bool((vm_c[:, :, :12] == 0.0).all()))
        self.assertTrue(bool((vm_c[:, :, 12:37] == 1.0).all()))
        self.assertFalse(bool(((vm_c > 0.0) & (vm_c < 1.0)).any()))
        self.assertFalse(bool(((am_c > 0.0) & (am_c < 1.0)).any()))
        self.assertIsNone(seg_c.ending_video)

        # Loosen / drop @chunk ref -> T2VA when no external refs
        out_loose, core_loose, _, _ = run_patch("keep_ending", ref_mode="no_video_ref")
        self.assertEqual(len(core_loose.ref2v_calls), 0)
        self.assertEqual(len(core_loose.i2v_calls), 1)
        self.assertNotIn("<Video 1>", out_loose.args[5])

    # ------------------------------------------------------------------
    # 4. H3C_ContinuityProtection active on chunk patches rooted at base seg_NNNN
    # ------------------------------------------------------------------
    def test_continuity_protection_active_on_patch_rooted_at_base_segment(self):
        t1 = "2026-11-30T01:00:01"
        base_v, base_a = _make_latents(124, pattern=True)
        base_entry = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [base_entry], "takes": []})

        patch_obj = {
            "id": "p1",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "exit_mode": "keep_ending",
            "prompt": "Keep @chunk kitchen; change sweater to red.",
            "audio_mode": "keep_original",
            "ref_mode": "video_ref",
            "bypass": False,
        }
        doc = document([box("a", 124, "Kitchen.", cut=True, patches=[patch_obj])], requires=[patches.FEATURE])
        doc["render_patch"] = "p1"
        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, latent, patch_segment, _, _, _ = out.args

        # Protection MUST be active (passthrough_reason is None) and rooted at base clip's seg_0001
        self.assertIsNone(protection.passthrough_reason(patch_segment))
        self.assertEqual(patch_segment.protection_source["status"], "ready")
        self.assertEqual(patch_segment.protection_source["source"]["stem"], "seg_0001")
        self.assertEqual(patch_segment.protection_source["source"]["created"], t1)

        # Anchor loading and prepare_latent succeed cleanly end-to-end on the chunk patch
        front, back, descriptor = protection.load_anchors(patch_segment)
        self.assertEqual(descriptor["source_stem"], "seg_0001")
        self.assertTrue(torch.equal(front, base_v[:, :, :1]))
        self.assertIsNone(back)  # suffix pin suppresses capstone
        prepared, originals = protection.prepare_latent(latent, patch_segment, front)
        self.assertEqual(originals.shape[2], 12)
        self.assertTrue(torch.equal(originals, base_v[:, :, :12]))

        # Near-start fresh clip with keep_ending (in_frame=0 -> suffix pin only): prefixless protection is active
        patch_near = {**patch_obj, "id": "p_near", "in_frame": 0, "out_frame": 20}
        doc_near = document([box("a", 124, "Kitchen.", cut=True, patches=[patch_near])], requires=[patches.FEATURE])
        doc_near["render_patch"] = "p_near"
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out_near = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_near),
            )
        _, _, lat_near, seg_near, _, _, _ = out_near.args
        self.assertIsNone(seg_near.carried_video)
        self.assertIsNotNone(seg_near.ending_video)
        self.assertEqual(seg_near.protection_source["status"], "ready")
        self.assertEqual(seg_near.protection_source["mode"], "patch_prefixless")
        self.assertIs(seg_near.protection_source["has_prefix_pin"], False)
        self.assertIsNone(protection.passthrough_reason(seg_near))
        front_n, back_n, desc_n = protection.load_anchors(seg_near)
        self.assertEqual(desc_n["mode"], "patch_prefixless")
        self.assertIs(desc_n["has_prefix_pin"], False)
        self.assertIsNone(back_n)
        prepared_n, originals_n = protection.prepare_latent(lat_near, seg_near, front_n)
        self.assertIsNone(originals_n)
        self.assertIn("noise_mask", prepared_n)

        # Near-start fresh clip with continue_to_end and no spatial mask (no pins at all): protection skips cleanly
        patch_unpinned = {
            **patch_obj,
            "id": "p_near_regen",
            "in_frame": 0,
            "out_frame": 20,
            "exit_mode": "continue_to_end",
        }
        doc_unpinned = document(
            [box("a", 124, "Kitchen.", cut=True, patches=[patch_unpinned])], requires=[patches.FEATURE]
        )
        doc_unpinned["render_patch"] = "p_near_regen"
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out_unpinned = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_unpinned),
            )
        seg_unpinned = out_unpinned.args[3]
        self.assertEqual(seg_unpinned.protection_source["status"], "skip")
        self.assertIsNotNone(protection.passthrough_reason(seg_unpinned))

    # ------------------------------------------------------------------
    # 5. Extensible PATCH_HANDLERS dispatch & windowed >362f patch
    # ------------------------------------------------------------------
    def test_patch_handlers_extensible_dispatch_and_windowed_over_362f(self):
        self.assertIn("ai_chunk", timeline_node.H3C_Timeline.PATCH_HANDLERS)

        t1 = "2026-11-30T01:00:01"
        base_v, base_a = _make_latents(498, pattern=True)
        base_entry = _write_segment(
            self.folder, "seg_0001", coded(498, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [base_entry], "takes": []})

        # Windowed >362f ai_chunk patch
        patch_long = {
            "id": "p_long",
            "kind": "ai_chunk",
            "in_frame": 200,
            "out_frame": 240,
            "exit_mode": "keep_ending",
            "prompt": "Fix @chunk hand.",
            "audio_mode": "keep_original",
            "ref_mode": "video_ref",
            "bypass": False,
        }
        doc = document(
            [box("a", 498, "Long clip.", cut=True, patches=[patch_long])],
            requires=[patches.FEATURE],
            max_frames=498,
        )
        doc["render_patch"] = "p_long"
        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, latent_long, seg_long, _, _, _ = out.args
        win_meta = seg_long.get("patch_window")
        self.assertFalse(win_meta["is_full_clip"])
        run_frames = win_meta["output_end_l"] - win_meta["output_start_l"]
        self.assertLessEqual(run_frames, 362)
        self.assertEqual(seg_long.frames, run_frames)
        self.assertEqual(fake_vae.encode_calls, 0)

        # Custom handler registered in PATCH_HANDLERS dispatches by patch["kind"]
        sentinel = object()
        custom_calls = []

        def fake_audio_handler(*args, **kwargs):
            custom_calls.append((args, kwargs))
            return sentinel

        patch_aud = {
            "id": "p_aud",
            "kind": "audio_patch",
            "in_frame": 20,
            "out_frame": 60,
            "audio_mode": "ai_audio_only",
            "prompt": "Thunderclap.",
            "bypass": False,
        }
        doc_aud = document(
            [box("a", 498, "Long clip.", cut=True, patches=[patch_aud])],
            requires=[patches.FEATURE],
            max_frames=498,
        )
        doc_aud["render_patch"] = "p_aud"
        with mock.patch.dict(timeline_node.H3C_Timeline.PATCH_HANDLERS, {"audio_patch": fake_audio_handler}):
            res = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_aud),
            )
        self.assertIs(res, sentinel)
        self.assertEqual(len(custom_calls), 1)

    # ------------------------------------------------------------------
    # 6. B2 Tail-Continuation Carry (on-grid trim_out, off-grid, tail patch)
    #    & Reversible Soft seam_warnings
    # ------------------------------------------------------------------
    def test_b2_on_grid_trim_out_tail_carry_zero_vae_guide_and_soft_seam_warnings(self):
        t_a = "2026-11-30T01:00:01"
        t_b = "2026-11-30T01:02:00"
        base_v, base_a = _make_latents(124, pattern=True)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t_a, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        # B originally continued unedited A (last 39f = [85..124), tokens 25:37)
        b_v, b_a = _make_latents(39 + 85, pattern=True)
        b_v[:, :, :12] = base_v[:, :, 25:37]
        seg_b = _write_segment(
            self.folder, "seg_0002", coded(85, 1, SIZE), 0.3, created=t_b, index=2, box_id="b",
            context_frames=39, video_latent=b_v, audio_latent=b_a,
            extra={"carried_from": t_a},
        )
        manifest = {"version": 1, "name": "seq_p", "segments": [seg_a, seg_b], "takes": []}
        store.write_manifest(self.folder, manifest)

        # Trim A.trim_out on-grid to 90 (= 17*5 + 5), leaving B with cut=False!
        doc_trimmed = document(
            [
                box("a", 124, "Clip A.", cut=True, trim_out=90),
                box("b", 85, "Clip B continues.", cut=False),
            ],
            requires=[patches.FEATURE],
        )
        parsed = rules.parse(json.dumps(doc_trimmed))
        self.assertFalse(parsed.boxes[1].cut)

        # 1. _resolve_tail_carry extracts exact [51..90) with ZERO VAE calls and frame 89 as guide (not frame 123 _last.png)
        fake_vae = FakeVideoVAE()
        tail_v, tail_a, guide = timeline_node._resolve_tail_carry(
            self.folder, parsed, 0, seg_a, 39, True, fake_vae, None
        )
        self.assertEqual(fake_vae.encode_calls, 0)
        self.assertEqual(fake_vae.decode_calls, 0)
        self.assertEqual(tail_v.shape[2], 12)
        self.assertTrue(torch.equal(tail_v, base_v[:, :, 15:27]))  # 51 // 17 * 5 = 15, +12 = 27
        expected_tick = round(51 * timing.AUDIO_TICKS_PER_SECOND / timing.FPS)
        self.assertTrue(torch.equal(tail_a, base_a[..., expected_tick:expected_tick + 65]))
        self.assertIsNotNone(guide)
        guide_u8 = (guide[0].clamp(0, 1) * 255).round().to(torch.uint8).numpy()
        self.assertEqual(label(guide_u8), (0, 89))  # exact trim_out - 1, NOT frame 123 (_last.png)!

        # 2. _status() emits soft seam_warnings on B WITHOUT flipping B.cut to True
        known = bridges.settings(SIZE, SIZE, 39, True)
        status = timeline_node._status(
            "seq_p", self.folder, parsed, manifest, lambda i, e: True, known=known
        )
        self.assertFalse(parsed.boxes[1].cut)
        self.assertIn("seam_warnings", status)
        self.assertIn("seam_warnings", status["boxes"][1])
        b_warns = status["boxes"][1]["seam_warnings"]
        self.assertTrue(any(w.get("kind") == "tail_changed" for w in b_warns))
        self.assertIn("video", status["boxes"][1])  # B's rendered video is preserved!

        # 3. Undo A.trim_out -> soft seam warning disappears cleanly (reversible!)
        doc_reverted = document(
            [
                box("a", 124, "Clip A.", cut=True),
                box("b", 85, "Clip B continues.", cut=False),
            ],
            requires=[patches.FEATURE],
        )
        parsed_rev = rules.parse(json.dumps(doc_reverted))
        status_rev = timeline_node._status(
            "seq_p", self.folder, parsed_rev, manifest, lambda i, e: True, known=known
        )
        self.assertNotIn("seam_warnings", status_rev["boxes"][1])

        # 4. Re-render B via H3C_Timeline.execute with A.trim_out=90 -> carries [51..90) + frame 89 guide!
        doc_rerender = copy.deepcopy(doc_trimmed)
        doc_rerender["render_box"] = 2
        fake_core = FakeCoreNodes()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out_b = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_rerender),
            )
        _, _, latent_b, seg_plan_b, _, _, _ = out_b.args
        self.assertEqual(fake_vae.encode_calls, 0)
        self.assertTrue(torch.equal(seg_plan_b.carried_video, base_v[:, :, 15:27]))
        self.assertEqual(len(fake_core.guide_calls), 1)
        self.assertEqual(fake_core.guide_calls[0]["frame_idx"], 39)
        passed_guide_u8 = (fake_core.guide_calls[0]["image"][0].clamp(0, 1) * 255).round().to(torch.uint8).numpy()
        self.assertEqual(label(passed_guide_u8), (0, 89))
        self.assertIn("carried_tail", seg_plan_b.timeline)

    def test_b2_tail_patched_carry_from_patch_safetensors_and_composited_stack(self):
        t_a = "2026-11-30T01:00:01"
        t_p = "2026-11-30T01:01:00"
        base_v, base_a = _make_latents(124, fill_v=0.1, fill_a=0.2)
        patch_v, patch_a = _make_latents(124, fill_v=0.9, fill_a=0.8)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t_a, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        patch_entry = _write_segment(
            self.folder, "patch@p1", coded(124, 2, SIZE), 0.8, created=t_p, box_id="a",
            patch_id="p1", base_take=t_a, video_latent=patch_v, audio_latent=patch_a,
            extra={"patch_window": {"is_full_clip": True, "context_frames": 0, "output_start_l": 0, "output_end_l": 124}},
        )
        manifest = {"version": 1, "name": "seq_p", "segments": [seg_a], "patches": [patch_entry], "takes": []}
        store.write_manifest(self.folder, manifest)

        # Unfaded tail patch with audio_mode="keep_original": zero-VAE video from patch@p1, original audio from seg_0001!
        p_unfaded = {
            "id": "p1",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 124,
            "exit_mode": "continue_to_end",
            "prompt": "Fix ending.",
            "audio_mode": "keep_original",
            "fade_in": 0,
            "fade_out": 0,
            "bypass": False,
        }
        parsed_u = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, patches=[p_unfaded]), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        fake_vae = FakeVideoVAE(fill=0.55)
        fake_avae = FakeAudioVAE(fill=0.44)
        tv, ta, guide = timeline_node._resolve_tail_carry(
            self.folder, parsed_u, 0, seg_a, 39, True, fake_vae, fake_avae
        )
        self.assertEqual(fake_vae.encode_calls, 0)
        self.assertEqual(fake_avae.encode_calls, 0)
        self.assertTrue(torch.equal(tv, patch_v[:, :, 25:37]))
        self.assertTrue(torch.equal(ta, base_a[..., 142:207]))
        g_u8 = (guide[0].clamp(0, 1) * 255).round().to(torch.uint8).numpy()
        self.assertEqual(label(g_u8), (2, 123))  # frame 123 from patch@p1.mp4!

        # Faded tail patch -> falls back to stacks.ensure_clip_stack + VAE encode
        p_faded = {**p_unfaded, "in_frame": 80, "fade_in": 6, "audio_mode": "regenerate"}
        parsed_f = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, patches=[p_faded]), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        tv_f, ta_f, guide_f = timeline_node._resolve_tail_carry(
            self.folder, parsed_f, 0, seg_a, 39, True, fake_vae, fake_avae
        )
        self.assertEqual(fake_vae.encode_calls, 1)
        self.assertEqual(fake_avae.encode_calls, 1)
        self.assertEqual(tv_f.shape[2], 12)
        self.assertEqual(ta_f.shape[-1], 65)
        self.assertIsNotNone(guide_f)

    # ------------------------------------------------------------------
    # 7. Carried hardening notes: check_lazy_status & slice_videos clamp
    # ------------------------------------------------------------------
    def test_check_lazy_status_guards_non_dict_json_and_handles_render_patch_lazily(self):
        # Non-dict JSON in check_lazy_status must raise rules.parse ValueError, NEVER AttributeError on .get()
        with self.assertRaisesRegex(ValueError, "JSON object"):
            timeline_node.H3C_Timeline.check_lazy_status(timeline="[]")

        # render_patch requests ONLY slots referenced in that patch's prompt
        patch_obj = {
            "id": "p1",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "prompt": "Match @chunk with @image1.",
            "bypass": False,
        }
        doc = document(
            [box("a", 124, "Uses @image2 and @video1.", cut=True, patches=[patch_obj])],
            requires=[patches.FEATURE],
        )
        doc["render_patch"] = "p1"
        needed = timeline_node.H3C_Timeline.check_lazy_status(
            timeline=json.dumps(doc),
            images={"image1": (None, "images.image1"), "image2": (None, "images.image2")},
            videos={"video1": (None, "videos.video1")},
        )
        self.assertEqual(needed, ["images.image1"])

    def test_slice_videos_clamps_negative_start_safely(self):
        vid = torch.arange(50 * 4 * 4 * 3, dtype=torch.float32).reshape(50, 4, 4, 3)
        aud = {"waveform": torch.zeros(1, 2, 16000), "sample_rate": 8000}
        out_imgs, out_auds = timeline_node.slice_videos(
            {"video1": vid},
            {"video_audio1": aud},
            ["video1"],
            -12,
            20,
            "box 2",
        )
        self.assertEqual(out_imgs["video1"].shape[0], 20)
        self.assertTrue(torch.equal(out_imgs["video1"], vid[:20]))
        self.assertEqual(out_auds["video_audio1"]["waveform"].shape[-1], timing.sample_at_frame(20, 8000))

    # ------------------------------------------------------------------
    # 8. Edge cases: continuing-clip frame-0 patch, split source_take patch,
    #    off-grid ref/trim fallback, tail-patch bypass reversibility & post-rerender clean check
    # ------------------------------------------------------------------
    def test_continuing_clip_frame_zero_and_split_source_take_patch_with_protection(self):
        t1 = "2026-11-30T01:00:01"
        t2 = "2026-11-30T01:01:00"
        # Continuing clip: ctx=39, rendered=119, total=158 (47 video tokens)
        t1_v, t1_a = _make_latents(124, fill_v=0.25, fill_a=0.2)
        cont_v, cont_a = _make_latents(158, pattern=True)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=t1_v, audio_latent=t1_a,
        )
        seg_b = _write_segment(
            self.folder, "seg_0002", coded(119, 1, SIZE), 0.3, created=t2, index=2, box_id="b",
            context_frames=39, video_latent=cont_v, audio_latent=cont_a,
        )
        manifest = {"version": 1, "name": "seq_p", "segments": [seg_a, seg_b], "takes": []}
        store.write_manifest(self.folder, manifest)

        patch_b0 = {
            "id": "pb0",
            "kind": "ai_chunk",
            "in_frame": 0,
            "out_frame": 20,
            "exit_mode": "keep_ending",
            "prompt": "Fix @chunk opening expression.",
            "audio_mode": "keep_original",
            "ref_mode": "video_ref",
            "bypass": False,
        }
        doc = document(
            [box("a", 124, "A.", cut=True), box("b", 119, "B.", cut=False, patches=[patch_b0])],
            requires=[patches.FEATURE],
        )
        doc["render_patch"] = "pb0"
        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, latent_b0, seg_b0, _, _, _ = out.args
        vm, am = latent_b0["noise_mask"].tensors
        # Prefix [0:12] frozen (39f carried context), active [12:20] (29f), suffix [20:47] frozen (90f)
        self.assertEqual(seg_b0.context_frames, 39)
        self.assertTrue(bool((vm[:, :, :12] == 0.0).all()))
        self.assertTrue(bool((vm[:, :, 12:20] == 1.0).all()))
        self.assertTrue(bool((vm[:, :, 20:47] == 0.0).all()))
        self.assertFalse(bool(((vm > 0.0) & (vm < 1.0)).any()))
        self.assertIsNone(protection.passthrough_reason(seg_b0))
        front, back, desc = protection.load_anchors(seg_b0)
        self.assertEqual(desc["source_stem"], "seg_0002")
        prepared, originals = protection.prepare_latent(latent_b0, seg_b0, front)
        self.assertEqual(originals.shape[2], 12)

        # Split right-half referencing archived T1 in takes/ + protection load_anchors
        # Give T3 distinctly different latents under the same stem seg_0001 to prove anchors load from takes/ (T1),
        # never from the newer active take in folder/ (T3)!
        now = datetime.datetime(2026, 11, 30, 1, 5, 0)
        rel_t1 = store.move_take(self.folder, "seg_0001", now)
        t3 = "2026-11-30T01:05:00"
        t3_v, t3_a = _make_latents(124, fill_v=0.95, fill_a=0.9)
        seg_a_new = _write_segment(
            self.folder, "seg_0001", coded(124, 2, SIZE), 0.2, created=t3, index=1, box_id="a",
            video_latent=t3_v, audio_latent=t3_a,
        )
        manifest_split = {
            "version": 1,
            "name": "seq_p",
            "segments": [seg_a_new],
            "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_t1}],
        }
        store.write_manifest(self.folder, manifest_split)
        patch_split = {
            "id": "psplit",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "exit_mode": "keep_ending",
            "prompt": "Keep @video1 sweater.",  # silent alias when 0 external videos connected
            "bypass": False,
        }
        doc_split = document(
            [
                box("a", 124, "Left.", cut=True, trim_out=60),
                box("a_r", 124, "Right.", cut=True, trim_in=60, trim_out=124, source_take=t1, source_box="a", patches=[patch_split]),
            ],
            requires=[patches.FEATURE],
        )
        doc_split["render_patch"] = "psplit"
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out_s = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_p",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_split),
            )
        _, _, latent_s, seg_s, _, prompt_s, _ = out_s.args
        self.assertEqual(prompt_s, "Keep <Video 1> sweater.")
        self.assertEqual(seg_s.get("base_take"), t1)
        self.assertIsNone(protection.passthrough_reason(seg_s))
        front_s, _, desc_s = protection.load_anchors(seg_s)
        self.assertEqual(desc_s["source_created"], t1)
        self.assertTrue(torch.equal(front_s, t1_v[:, :, :1]))
        anc_s, off_s = protection.load_anchor_clip(seg_s, desc_s)
        self.assertTrue(torch.equal(anc_s, t1_v[:, :, off_s:off_s + anc_s.shape[2]]))
        protection.prepare_latent(latent_s, seg_s, front_s)

    def test_off_grid_ref_and_trim_fallbacks_and_tail_patch_seam_warning_reversibility(self):
        t_a = "2026-11-30T01:00:01"
        t_b = "2026-11-30T01:02:00"
        t_p = "2026-11-30T01:03:00"
        base_v, base_a = _make_latents(124, pattern=True)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t_a, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        b_v, b_a = _make_latents(39 + 85, pattern=True)
        b_v[:, :, :12] = base_v[:, :, 25:37]
        seg_b = _write_segment(
            self.folder, "seg_0002", coded(85, 1, SIZE), 0.3, created=t_b, index=2, box_id="b",
            context_frames=39, video_latent=b_v, audio_latent=b_a,
            extra={"carried_from": t_a},
        )
        patch_entry = _write_segment(
            self.folder, "patch@ptail", coded(124, 2, SIZE), 0.2, created=t_p, box_id="a",
            patch_id="ptail", base_take=t_a,
        )
        manifest = {"version": 1, "name": "seq_p", "segments": [seg_a, seg_b], "patches": [patch_entry], "takes": []}
        store.write_manifest(self.folder, manifest)

        # 1. Off-grid load_chunk_reference falls back to latents.window(..., vae=vae)
        off_win = patches.PatchWindow(
            prefix_start_l=0, edit_start_l=39, edit_end_l=85, suffix_end_l=124, total_l=124,
            context_frames=0, output_start_l=0, output_end_l=124, ref_start_l=10, ref_frames=56,
            snapped_start=39, snapped_end=85, has_prefix_pin=True, has_suffix_pin=True, is_full_clip=True,
        )
        fake_vae = FakeVideoVAE(fill=0.33)
        chunk_item, chunk_block = conditioning.load_chunk_reference(self.folder, seg_a, off_win, fake_vae)
        self.assertEqual(fake_vae.encode_calls, 1)
        self.assertEqual(chunk_block["latent"].shape[2], timing.tokens_for_frames(56))

        # 2. Off-grid trim_out=80 uses latents.window(..., vae=vae) and extracts frame 79
        parsed_off = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, trim_out=80), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        fake_vae2 = FakeVideoVAE(fill=0.44)
        tv_off, ta_off, guide_off = timeline_node._resolve_tail_carry(
            self.folder, parsed_off, 0, seg_a, 39, True, fake_vae2, None
        )
        self.assertEqual(fake_vae2.encode_calls, 1)
        self.assertEqual(tv_off.shape[2], 12)
        g_off_u8 = (guide_off[0].clamp(0, 1) * 255).round().to(torch.uint8).numpy()
        self.assertEqual(label(g_off_u8), (0, 79))

        # 3. Active tail patch emits soft seam_warnings; bypassing it clears the warning; mid-clip patch emits none
        known = bridges.settings(SIZE, SIZE, 39, True)
        p_tail = {"id": "ptail", "kind": "ai_chunk", "in_frame": 80, "out_frame": 124, "prompt": "Fix tail.", "bypass": False}
        parsed_tail = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, patches=[p_tail]), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        st_tail = timeline_node._status("seq_p", self.folder, parsed_tail, manifest, lambda i, e: True, known=known)
        self.assertTrue(any(w["kind"] == "tail_changed" for w in st_tail["boxes"][1].get("seam_warnings", [])))

        p_tail_bypassed = {**p_tail, "bypass": True}
        parsed_bypass = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, patches=[p_tail_bypassed]), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        st_bypass = timeline_node._status("seq_p", self.folder, parsed_bypass, manifest, lambda i, e: True, known=known)
        self.assertNotIn("seam_warnings", st_bypass["boxes"][1])

        p_mid = {"id": "ptail", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "prompt": "Fix mid.", "bypass": False}
        parsed_mid = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, patches=[p_mid]), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        st_mid = timeline_node._status("seq_p", self.folder, parsed_mid, manifest, lambda i, e: True, known=known)
        self.assertNotIn("seam_warnings", st_mid["boxes"][1])

        # 4. After B is re-rendered from trimmed A (trim_out=90), box_checks.stale_continuation_problem is None
        parsed_trim90 = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, trim_out=90), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        tail_digest_90 = timeline_node._tail_carry_digest(self.folder, parsed_trim90, 0, seg_a, manifest, 39, carried_audio=True)
        b_v90, b_a90 = _make_latents(39 + 85, pattern=True)
        b_v90[:, :, :12] = base_v[:, :, 15:27]
        seg_b90 = _write_segment(
            self.folder, "seg_0002", coded(85, 1, SIZE), 0.3, created="2026-11-30T01:04:00", index=2, box_id="b",
            context_frames=39, video_latent=b_v90, audio_latent=b_a90,
            extra={"carried_from": t_a}, timeline_extra={"carried_tail": tail_digest_90},
        )
        manifest_90 = {"version": 1, "name": "seq_p", "segments": [seg_a, seg_b90], "patches": [patch_entry], "takes": []}
        store.write_manifest(self.folder, manifest_90)
        self.assertIsNone(box_checks.stale_continuation_problem(
            self.folder, parsed_trim90, 1, seg_b90, {1: seg_a, 2: seg_b90}
        ))
        st_90 = timeline_node._status("seq_p", self.folder, parsed_trim90, manifest_90, lambda i, e: True, known=known)
        self.assertNotIn("seam_warnings", st_90["boxes"][1])

    def test_execute_patch_with_external_video1_shifts_tags_and_enforces_slot_cap(self):
        t1 = "2026-11-30T01:00:01"
        base_entry = _write_segment(self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [base_entry], "takes": []})

        patch_ext = {
            "id": "pext",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "prompt": "Match @chunk lighting with @video1 camera.",
            "bypass": False,
        }
        doc = document([box("a", 124, "A.", cut=True, patches=[patch_ext])], requires=[patches.FEATURE])
        doc["render_patch"] = "pext"
        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        clip = RecordingClip()
        ext_vid = torch.ones(22, SIZE, SIZE, 3)
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=clip, vae=fake_vae, name="seq_p", width=SIZE, height=SIZE,
                context_frames=39, carry_audio=True, timeline=json.dumps(doc),
                videos={"video1": ext_vid},
            )
        pos, _, _, _, _, prompt, _ = out.args
        self.assertEqual(prompt, "Match <Video 1> lighting with <Video 2> camera.")
        self.assertEqual([item["type"] for item in clip.calls[0]["ref_items"]], ["video", "video"])
        refs = pos[0][1]["minimax_refs"]
        self.assertEqual(len(refs), 2)
        self.assertNotIn("external_name", refs[0])
        self.assertEqual(refs[1].get("external_name"), "ref_video_1")

        # 3 external videos alongside @chunk raises slot-cap ValueError
        patch_cap = {**patch_ext, "id": "pcap", "prompt": "Blend @chunk with @video1, @video2 and @video3."}
        doc_cap = document([box("a", 124, "A.", cut=True, patches=[patch_cap])], requires=[patches.FEATURE])
        doc_cap["render_patch"] = "pcap"
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            with self.assertRaisesRegex(ValueError, r"2 external|slot cap|at most 3"):
                timeline_node.H3C_Timeline.execute(
                    clip=clip, vae=fake_vae, name="seq_p", width=SIZE, height=SIZE,
                    context_frames=39, carry_audio=True, timeline=json.dumps(doc_cap),
                    videos={"video1": ext_vid, "video2": ext_vid, "video3": ext_vid},
                )

    # ------------------------------------------------------------------
    # 9. Review Fix Round 1 regressions (#2-#9)
    # ------------------------------------------------------------------
    def test_fix_important_2_post_rerender_trim_undo_stays_soft_tail_changed_while_take_swap_stays_hard(self):
        t_a = "2026-11-30T01:00:01"
        t_a2 = "2026-11-30T01:09:00"
        base_v, base_a = _make_latents(124, pattern=True)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t_a, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        manifest_init = {"version": 1, "name": "seq_p", "segments": [seg_a], "takes": []}
        store.write_manifest(self.folder, manifest_init)

        parsed_trim90 = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, trim_out=90), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        tail_90 = timeline_node._tail_carry_digest(self.folder, parsed_trim90, 0, seg_a, manifest_init, 39, carried_audio=True)
        b_v90, b_a90 = _make_latents(39 + 85, pattern=True)
        b_v90[:, :, :12] = base_v[:, :, 15:27]
        seg_b90 = _write_segment(
            self.folder, "seg_0002", coded(85, 1, SIZE), 0.3, created="2026-11-30T01:04:00", index=2, box_id="b",
            context_frames=39, video_latent=b_v90, audio_latent=b_a90,
            extra={"carried_from": t_a}, timeline_extra={"carried_tail": tail_90},
        )
        manifest = {"version": 1, "name": "seq_p", "segments": [seg_a, seg_b90], "takes": []}
        store.write_manifest(self.folder, manifest)
        known = bridges.settings(SIZE, SIZE, 39, True)

        # Undo A.trim_out back to None (same base take t_a!): MUST NOT emit hard stale_continuation;
        # _status() must emit reversible soft tail_changed warning instead.
        parsed_untrimmed = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        self.assertIsNone(box_checks.stale_continuation_problem(
            self.folder, parsed_untrimmed, 1, seg_b90, {1: seg_a, 2: seg_b90}
        ))
        st_undo = timeline_node._status("seq_p", self.folder, parsed_untrimmed, manifest, lambda i, e: True, known=known)
        kinds = [w["kind"] for w in st_undo["boxes"][1].get("seam_warnings", [])]
        self.assertIn("tail_changed", kinds)
        self.assertNotIn("stale_continuation", kinds)

        # Re-rendering A to a new take t_a2 (carried_from != prev_created): MUST still trigger hard stale_continuation!
        base_v2, base_a2 = _make_latents(124, fill_v=0.88, fill_a=0.5)
        seg_a2 = _write_segment(
            self.folder, "seg_0001", coded(124, 2, SIZE), 0.2, created=t_a2, index=1, box_id="a",
            video_latent=base_v2, audio_latent=base_a2,
        )
        manifest2 = {"version": 1, "name": "seq_p", "segments": [seg_a2, seg_b90], "takes": []}
        store.write_manifest(self.folder, manifest2)
        hard = box_checks.stale_continuation_problem(
            self.folder, parsed_untrimmed, 1, seg_b90, {1: seg_a2, 2: seg_b90}
        )
        self.assertIsNotNone(hard)
        self.assertEqual(hard["kind"], "stale_continuation")

    def test_fix_important_3_and_4_lazy_wired_video_blocks_alias_and_video_audio1_never_aliases(self):
        t1 = "2026-11-30T01:00:01"
        base_entry = _write_segment(self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [base_entry], "takes": []})

        # Important #3: wired but lazy-unevaluated videos={"video2": None} MUST block silent @video1 aliasing!
        p_alias = {
            "id": "p_lazy",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "prompt": "Keep @video1 sweater.",
            "bypass": False,
        }
        doc = document([box("a", 124, "A.", cut=True, patches=[p_alias])], requires=[patches.FEATURE])
        doc["render_patch"] = "p_lazy"
        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            with self.assertRaisesRegex(ValueError, r"video1.*not connected"):
                timeline_node.H3C_Timeline.execute(
                    clip=RecordingClip(),
                    vae=fake_vae,
                    name="seq_p",
                    width=SIZE,
                    height=SIZE,
                    context_frames=39,
                    carry_audio=True,
                    timeline=json.dumps(doc),
                    videos={"video2": None},  # ComfyUI unevaluated lazy wired slot!
                )

        # Important #4: @video_audio1 without @video1 when connected == [] MUST NOT trigger silent @video1 alias!
        rewritten, tags = rules.resolve_chunk_prompt("Use @chunk visuals with @video_audio1 soundtrack", [])
        self.assertEqual(tags.get("chunk"), "<Video 1>")
        self.assertEqual(tags.get("video1"), "<Video 2>")
        self.assertNotEqual(tags.get("video1"), "<Video 1>")

        p_va = {
            "id": "p_va",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "prompt": "Use @chunk visuals with @video_audio1 soundtrack.",
            "bypass": False,
        }
        doc_va = document([box("a", 124, "A.", cut=True, patches=[p_va])], requires=[patches.FEATURE])
        doc_va["render_patch"] = "p_va"
        fake_audio = {"waveform": torch.zeros(1, 2, 8000), "sample_rate": 8000}
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            with self.assertRaisesRegex(ValueError, r"video1.*not connected"):
                timeline_node.H3C_Timeline.execute(
                    clip=RecordingClip(),
                    vae=fake_vae,
                    name="seq_p",
                    width=SIZE,
                    height=SIZE,
                    context_frames=39,
                    carry_audio=True,
                    timeline=json.dumps(doc_va),
                    video_audios={"video_audio1": fake_audio},
                )

    def test_fix_minors_legacy_layers_pinned_precedence_stale_render_box_and_e2e_save_patch(self):
        t_a = "2026-11-30T01:00:01"
        t_b = "2026-11-30T01:02:00"
        t_pin = "2026-11-30T00:30:00"
        base_v, base_a = _make_latents(124, fill_v=0.2, fill_a=0.1)
        pin_v, pin_a = _make_latents(124, fill_v=0.65, fill_a=0.4)
        seg_pin = _write_segment(
            self.folder, "seg_0001", coded(124, 2, SIZE), 0.4, created=t_pin, index=1, box_id="a",
            video_latent=pin_v, audio_latent=pin_a,
        )
        now = datetime.datetime(2026, 11, 30, 0, 45, 0)
        rel_pin = store.move_take(self.folder, "seg_0001", now)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.1, created=t_a, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        b_v, b_a = _make_latents(39 + 85, pattern=True)
        b_v[:, :, :12] = base_v[:, :, 25:37]
        seg_b = _write_segment(
            self.folder, "seg_0002", coded(85, 1, SIZE), 0.3, created=t_b, index=2, box_id="b",
            context_frames=39, video_latent=b_v, audio_latent=b_a,
            extra={"carried_from": t_a},
        )
        manifest = {
            "version": 1,
            "name": "seq_p",
            "segments": [seg_a, seg_b],
            "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_pin}],
        }
        store.write_manifest(self.folder, manifest)
        known = bridges.settings(SIZE, SIZE, 39, True)

        # Minor #5: legacy layers clip without carried_tail does NOT emit spurious tail_changed warning
        parsed_layers = rules.parse(json.dumps(document([box("a", 124, "A.", cut=True), box("b", 85, "B.", cut=False)])))
        parsed_layers.layers = {"a": [{"id": "a2", "seed": 2, "prompt": "Alt."}]}
        st_layers = timeline_node._status("seq_p", self.folder, parsed_layers, manifest, lambda i, e: True, known=known)
        self.assertNotIn("seam_warnings", st_layers["boxes"][1])

        # Minor #6: source_take takes precedence over positional seg_0001 in _resolve_tail_carry
        parsed_pin = rules.parse(json.dumps(document(
            [box("a", 124, "A.", cut=True, source_take=t_pin), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))
        fake_vae = FakeVideoVAE()
        tv_pin, ta_pin, _ = timeline_node._resolve_tail_carry(
            self.folder, parsed_pin, 0, seg_a, 39, True, fake_vae, None
        )
        self.assertTrue(torch.equal(tv_pin, pin_v))

        # Minor #7: stale render_box in JSON must NOT trigger regeneration block when render_patch is set
        p1 = {
            "id": "p_e2e",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "exit_mode": "keep_ending",
            "prompt": "Fix @chunk sweater.",
            "bypass": False,
        }
        doc_e2e = document(
            [box("a", 124, "A changed prompt.", cut=True, patches=[p1]), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )
        doc_e2e["render_box"] = 1  # stale render_box present alongside render_patch!
        doc_e2e["render_patch"] = "p_e2e"
        fake_core = FakeCoreNodes()
        with mock.patch.object(conditioning, "_core", return_value=fake_core), \
                mock.patch.object(timeline_node.regeneration, "inspect", side_effect=AssertionError("should not inspect render_box")):
            out_full = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(), vae=fake_vae, name="seq_p", width=SIZE, height=SIZE,
                context_frames=39, carry_audio=True, timeline=json.dumps(doc_e2e),
            )

        # Minor #9: E2E _render_ai_chunk_patch -> H3C_SaveSegment.execute (full-clip <=362f)
        _, _, lat_full, seg_full, _, _, _ = out_full.args
        v_s, a_s = latents.split_h3_latent(lat_full, "e2e")
        # Simulate sampler keeping frozen [0:12] & [25:37] exact and writing new tokens in [12:25]
        v_out = v_s.clone()
        v_out[:, :, 12:25] = 0.77
        a_out = a_s.clone()
        a_out[..., 65:142] = 0.55
        sampled_full = _av_latent(v_out, a_out)
        audio_full = {"waveform": torch.zeros(1, 2, timing.sample_at_frame(124, RATE)), "sample_rate": RATE}
        nodes.H3C_SaveSegment.execute(
            seg_full, sampled_full, 24.0, False, 16, images=coded(124, 1, SIZE), audio=audio_full
        )
        saved_m = store.load_manifest(self.folder)
        p_entry = next(e for e in saved_m["patches"] if e["patch"] == "p_e2e")
        self.assertEqual(p_entry["base_take"], t_a)
        self.assertEqual(p_entry["video"]["frames"], 124)
        pv, _ = store.load_segment_latents(self.folder, p_entry)
        self.assertTrue(torch.equal(pv[:, :, :12], base_v[:, :, :12]))
        self.assertTrue(torch.allclose(pv[:, :, 12:25], torch.full_like(pv[:, :, 12:25], 0.77)))
        self.assertTrue(torch.equal(pv[:, :, 25:37], base_v[:, :, 25:37]))

        # Minor #9: E2E _render_ai_chunk_patch -> H3C_SaveSegment.execute (windowed >362f splice into full latent)
        t_long = "2026-11-30T01:10:00"
        long_v, long_a = _make_latents(498, fill_v=0.15, fill_a=0.1)
        seg_long = _write_segment(
            self.folder, "seg_0001", coded(498, 0, SIZE), 0.1, created=t_long, index=1, box_id="a",
            video_latent=long_v, audio_latent=long_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [seg_long], "takes": []})
        p_win = {
            "id": "p_win",
            "kind": "ai_chunk",
            "in_frame": 200,
            "out_frame": 240,
            "exit_mode": "keep_ending",
            "prompt": "Fix @chunk hand.",
            "bypass": False,
        }
        doc_win = document(
            [box("a", 498, "Long.", cut=True, patches=[p_win])],
            requires=[patches.FEATURE],
            max_frames=498,
        )
        doc_win["render_patch"] = "p_win"
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out_win = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(), vae=fake_vae, name="seq_p", width=SIZE, height=SIZE,
                context_frames=39, carry_audio=True, timeline=json.dumps(doc_win),
            )
        _, _, lat_win, seg_win, _, _, _ = out_win.args
        wv, wa = latents.split_h3_latent(lat_win, "e2e_win")
        wmeta = seg_win.get("patch_window")
        self.assertFalse(wmeta["is_full_clip"])
        run_f = wmeta["output_end_l"] - wmeta["output_start_l"]
        t_off = nodes._frame_to_token(wmeta["output_start_l"])
        t0 = nodes._frame_to_token(wmeta["edit_start_l"])
        t1_tok = nodes._frame_to_token(wmeta["edit_end_l"])
        wv_out = wv.clone()
        wv_out[:, :, (t0 - t_off):(t1_tok - t_off)] = 0.82
        sampled_win = _av_latent(wv_out, wa.clone())
        audio_win = {"waveform": torch.zeros(1, 2, timing.sample_at_frame(run_f, RATE)), "sample_rate": RATE}
        nodes.H3C_SaveSegment.execute(
            seg_win, sampled_win, 24.0, False, 16, images=coded(run_f, 2, SIZE), audio=audio_win
        )
        saved_m2 = store.load_manifest(self.folder)
        pw_entry = next(e for e in saved_m2["patches"] if e["patch"] == "p_win")
        self.assertTrue(pw_entry.get("latent_is_full_clip"))
        self.assertEqual(pw_entry["base_take"], t_long)
        spliced_v, _ = store.load_segment_latents(self.folder, pw_entry)
        self.assertEqual(spliced_v.shape[2], long_v.shape[2])
        self.assertTrue(torch.equal(spliced_v[:, :, :t0], long_v[:, :, :t0]))
        self.assertTrue(torch.allclose(spliced_v[:, :, t0:t1_tok], torch.full_like(spliced_v[:, :, t0:t1_tok], 0.82)))
        self.assertTrue(torch.equal(spliced_v[:, :, t1_tok:], long_v[:, :, t1_tok:]))

        # Minor #8: H3C_ContinuityProtection.execute formats source_box (never "None") when source_index is None
        fake_model = mock.MagicMock()
        fake_model.model_options = {}
        with mock.patch.object(protection, "load_anchors", return_value=(None, None, {"mode": "continuation", "source_index": None, "source_box": "a_r"})), \
                mock.patch.object(protection, "load_anchor_clip", return_value=(None, 0)), \
                mock.patch.object(protection, "prepare_latent", return_value=({}, None)), \
                mock.patch.object(protection, "patch_model", return_value=(fake_model, object())):
            prot_out = protection.H3C_ContinuityProtection.execute(fake_model, lat_full, seg_full)
        self.assertIn("anchor box a_r", prot_out.args[3])
        self.assertNotIn("anchor box None", prot_out.args[3])

    # ------------------------------------------------------------------
    # 10. Final Review I2 — Studio pictures & voice clips mentioned solely in ai_chunk prompt
    # ------------------------------------------------------------------
    def test_final_review_i2_ai_chunk_loads_patch_only_studio_picture_and_voice_clip(self):
        from PIL import Image
        import folder_paths
        from h3_continuity import audio_tracks

        t1 = "2026-11-30T03:00:01"
        base_entry = _write_segment(self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_p", "segments": [base_entry], "takes": []})

        input_dir = os.path.join(self.tmp, "input")
        os.makedirs(os.path.join(input_dir, "pictures"), exist_ok=True)
        os.makedirs(os.path.join(input_dir, "voices"), exist_ok=True)
        pic_path = os.path.join(input_dir, "pictures", "prop.png")
        Image.fromarray(np.full((SIZE, SIZE, 3), 180, dtype=np.uint8)).save(pic_path)
        voice_path = os.path.join(input_dir, "voices", "mara.wav")
        with open(voice_path, "wb") as fh:
            fh.write(b"RIFF")

        pic_desc = {"filename": "prop.png", "subfolder": "pictures", "type": "input"}
        voice_desc = {"filename": "mara.wav", "subfolder": "voices", "type": "input"}
        patch_refs = {
            "id": "p_studio_refs",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "prompt": "In @chunk, show @image17 while @audio4 speaks softly.",
            "bypass": False,
        }
        # Parent box prompt intentionally does NOT mention @image17 or @audio4!
        doc = document(
            [box("a", 124, "Plain room with no refs.", cut=True, patches=[patch_refs])],
            requires=[patches.FEATURE],
            pictures=[{"slot": "image17", "title": "Prop", "file": pic_desc}],
            voice_clips=[{"slot": "audio4", "title": "Mara", "file": voice_desc}],
        )
        doc["render_patch"] = "p_studio_refs"

        fake_voice_audio = {"waveform": torch.zeros(1, 2, 1600), "sample_rate": 32000}
        fake_core = FakeCoreNodes()
        fake_vae = FakeVideoVAE()
        fake_avae = FakeAudioVAE()
        clip = RecordingClip()

        with mock.patch.object(folder_paths, "get_directory_by_type", side_effect=lambda t: input_dir), \
                mock.patch.object(folder_paths, "get_input_directory", return_value=input_dir), \
                mock.patch.object(audio_tracks, "read", return_value=fake_voice_audio), \
                mock.patch.object(conditioning, "_core", return_value=fake_core):
            # Missing audio_vae when patch sends a voice clip raises clear error
            with self.assertRaisesRegex(ValueError, "audio VAE"):
                timeline_node.H3C_Timeline.execute(
                    clip=clip, vae=fake_vae, audio_vae=None, name="seq_p", width=SIZE, height=SIZE,
                    context_frames=39, carry_audio=True, timeline=json.dumps(doc),
                )
            # With audio_vae connected, both patch-only @image2 and @audio2 load and flow into conditioning
            out = timeline_node.H3C_Timeline.execute(
                clip=clip, vae=fake_vae, audio_vae=fake_avae, name="seq_p", width=SIZE, height=SIZE,
                context_frames=39, carry_audio=True, timeline=json.dumps(doc),
            )
        _, _, _, _, _, prompt, _ = out.args
        self.assertEqual(prompt, "In <Video 1>, show <Picture 1> while <Audio 1> speaks softly.")
        self.assertEqual([item["type"] for item in clip.calls[0]["ref_items"]], ["image", "video", "audio"])

    def test_spatial_mask_tail_patch_skips_fast_path_3_and_invalidates_tail_carry_digest(self):
        from PIL import Image
        import folder_paths
        from h3_continuity import shot_preview

        t_a = "2026-11-30T01:00:01"
        t_p = "2026-11-30T01:01:00"
        base_v, base_a = _make_latents(124, fill_v=0.1, fill_a=0.2)
        patch_v, patch_a = _make_latents(124, fill_v=0.9, fill_a=0.8)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t_a, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        patch_entry = _write_segment(
            self.folder, "patch@p1", coded(124, 2, SIZE), 0.8, created=t_p, box_id="a",
            patch_id="p1", base_take=t_a, video_latent=patch_v, audio_latent=patch_a,
            extra={"patch_window": {"is_full_clip": True, "context_frames": 0, "output_start_l": 0, "output_end_l": 124}},
        )
        manifest = {"version": 1, "name": "seq_p", "segments": [seg_a], "patches": [patch_entry], "takes": []}
        store.write_manifest(self.folder, manifest)

        mask_out = os.path.join(self.folder, "_mask_out")
        mask_dir = os.path.join(mask_out, "h3_previews")
        os.makedirs(mask_dir, exist_ok=True)
        base_mask_path = os.path.join(mask_dir, "tail_mask_base.png")
        kf_mask_path = os.path.join(mask_dir, "tail_mask_kf.png")
        Image.new("L", (SIZE, SIZE), 255).save(base_mask_path)
        Image.new("L", (SIZE, SIZE), 128).save(kf_mask_path)
        base_file = {"filename": "tail_mask_base.png", "subfolder": "h3_previews", "type": "output"}
        kf_file = {"filename": "tail_mask_kf.png", "subfolder": "h3_previews", "type": "output"}

        base_patch = {
            "id": "p1",
            "kind": "ai_chunk",
            "in_frame": 39,
            "out_frame": 124,
            "exit_mode": "continue_to_end",
            "prompt": "Fix ending.",
            "audio_mode": "keep_original",
            "fade_in": 0,
            "fade_out": 0,
            "bypass": False,
        }
        sm_base = {
            "file": base_file,
            "feather_px": 4,
            "dilation_px": 2,
            "invert": False,
            "keyframes": [
                {"frame": 85, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": kf_file},
            ],
        }

        with mock.patch.object(folder_paths, "get_directory_by_type", side_effect=lambda t: mask_out), \
                mock.patch.object(folder_paths, "get_output_directory", return_value=mask_out):
            # 1. Both ai_chunk and keyframe_chunk with spatial_mask must skip Fast Path 3, invoke ensure_clip_stack, and VAE-encode
            for kind in ("ai_chunk", "keyframe_chunk"):
                p_masked = {**base_patch, "kind": kind, "spatial_mask": copy.deepcopy(sm_base)}
                if kind == "keyframe_chunk":
                    p_masked["guide_frame"] = 85
                parsed_m = rules.parse(json.dumps(document(
                    [box("a", 124, "A.", cut=True, patches=[p_masked]), box("b", 85, "B.", cut=False)],
                    requires=[patches.FEATURE],
                )))
                # Disconnected VAE preserves existing composited-clip ValueError
                with self.assertRaisesRegex(ValueError, "connect vae to continue from composited clip 1"):
                    timeline_node._resolve_tail_carry(self.folder, parsed_m, 0, seg_a, 39, True, None, None)

                fake_vae = FakeVideoVAE(fill=0.61)
                with mock.patch.object(stacks, "ensure_clip_stack", wraps=stacks.ensure_clip_stack) as spy_stack:
                    tv, ta, guide = timeline_node._resolve_tail_carry(
                        self.folder, parsed_m, 0, seg_a, 39, True, fake_vae, None
                    )
                self.assertEqual(spy_stack.call_count, 1)
                self.assertEqual(fake_vae.encode_calls, 1)
                self.assertTrue(torch.allclose(tv, torch.full_like(tv, 0.61)))
                self.assertTrue(torch.equal(ta, base_a[..., 142:207]))
                self.assertIsNotNone(guide)

            # 2. _tail_carry_digest preserves exact legacy digest when spatial_mask is None
            parsed_unmasked = rules.parse(json.dumps(document(
                [box("a", 124, "A.", cut=True, patches=[base_patch]), box("b", 85, "B.", cut=False)],
                requires=[patches.FEATURE],
            )))
            d_unmasked = timeline_node._tail_carry_digest(
                self.folder, parsed_unmasked, 0, seg_a, manifest, 39, carried_audio=True
            )
            legacy_payload = {
                "base": t_a,
                "end": 124,
                "context": 39,
                "freeze": None,
                "layers": False,
                "patches": [{
                    "id": "p1",
                    "kind": "ai_chunk",
                    "in": 39,
                    "out": 124,
                    "fade_in": 0,
                    "fade_out": 0,
                    "audio_mode": "keep_original",
                    "gain_db": None,
                    "created": t_p,
                }],
            }
            self.assertEqual(d_unmasked, rules._digest(legacy_payload))

            # 3. Editing mask settings or overwriting base/keyframe PNG files invalidates _tail_carry_digest
            def _digest_for(sm):
                parsed = rules.parse(json.dumps(document(
                    [box("a", 124, "A.", cut=True, patches=[{**base_patch, "spatial_mask": sm}]), box("b", 85, "B.", cut=False)],
                    requires=[patches.FEATURE],
                )))
                return timeline_node._tail_carry_digest(self.folder, parsed, 0, seg_a, manifest, 39, carried_audio=True)

            d_masked = _digest_for(copy.deepcopy(sm_base))
            self.assertNotEqual(d_masked, d_unmasked)
            self.assertNotEqual(_digest_for({**copy.deepcopy(sm_base), "feather_px": 12}), d_masked)
            self.assertNotEqual(_digest_for({**copy.deepcopy(sm_base), "dilation_px": 8}), d_masked)
            self.assertNotEqual(_digest_for({**copy.deepcopy(sm_base), "invert": True}), d_masked)
            sm_kf_changed = copy.deepcopy(sm_base)
            sm_kf_changed["keyframes"][0]["tx"] = 10.0
            self.assertNotEqual(_digest_for(sm_kf_changed), d_masked)

            # Overwrite base mask PNG
            self.assertEqual(shot_preview.resolve_patch_mask_path(base_file), base_mask_path)
            st_before = os.stat(base_mask_path)
            Image.new("L", (SIZE, SIZE), 64).save(base_mask_path)
            os.utime(base_mask_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 1_000_000_000))
            d_after_base_png = _digest_for(copy.deepcopy(sm_base))
            self.assertNotEqual(d_after_base_png, d_masked)

            # Overwrite keyframe mask PNG
            st_kf_before = os.stat(kf_mask_path)
            Image.new("L", (SIZE, SIZE), 32).save(kf_mask_path)
            os.utime(kf_mask_path, ns=(st_kf_before.st_atime_ns, st_kf_before.st_mtime_ns + 1_000_000_000))
            d_after_kf_png = _digest_for(copy.deepcopy(sm_base))
            self.assertNotEqual(d_after_kf_png, d_after_base_png)

    def test_composited_tail_carry_exact_tick_alignment_at_22_73_124_frames(self):
        """Composited tail carry at 22, 73, and 124 context frames must feed exact expected_ticks * hop
        samples via encode_audio_chunked(align='end') with zero trailing zero-padding at the seam."""
        from h3_continuity import chunked_encode

        class Strict32kAudioVAE:
            audio_sample_rate = 32000

            def __init__(self):
                self.input_shapes = []

            def encode(self, wave_blc):
                self.input_shapes.append(tuple(int(x) for x in wave_blc.shape))
                b, samples, ch = wave_blc.shape
                hop = 800
                # Realistic floor-dividing encoder: 29,333 samples yields only 36 ticks (not 37)!
                ticks = max(1, samples // hop)
                trimmed = wave_blc[:, : ticks * hop, :].reshape(b, ticks, hop, ch)
                per_tick = trimmed.mean(dim=2).permute(0, 2, 1)  # [B, C, ticks]
                return per_tick.unsqueeze(1).expand(b, 32, ch, ticks).contiguous()

        t_a = "2026-11-30T01:00:01"
        t_p = "2026-11-30T01:01:00"
        base_v, base_a = _make_latents(141, fill_v=0.1, fill_a=0.2)
        patch_v, patch_a = _make_latents(141, fill_v=0.9, fill_a=0.8)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(141, 0, SIZE), 0.2, created=t_a, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        patch_entry = _write_segment(
            self.folder, "patch@p1", coded(141, 2, SIZE), 0.8, created=t_p, box_id="a",
            patch_id="p1", base_take=t_a, video_latent=patch_v, audio_latent=patch_a,
            extra={"patch_window": {"is_full_clip": True, "context_frames": 0, "output_start_l": 0, "output_end_l": 141}},
        )
        # Write 32 kHz stereo waveforms with distinct non-zero L/R levels so any zero-padded tick stands out.
        n_32k = timing.sample_at_frame(141, 32000)
        wave_32k = torch.stack([
            torch.full((n_32k,), 0.75, dtype=torch.float32),
            torch.full((n_32k,), -0.50, dtype=torch.float32),
        ], dim=0)
        seg_a["audio_sample_rate"] = 32000
        patch_entry["audio_sample_rate"] = 32000
        store.save_segment(self.folder, seg_a, base_v, base_a, wave_32k)
        store.save_segment(self.folder, patch_entry, patch_v, patch_a, wave_32k)
        manifest = {"version": 1, "name": "seq_p", "segments": [seg_a], "patches": [patch_entry], "takes": []}
        store.write_manifest(self.folder, manifest)

        p_faded = {
            "id": "p1",
            "kind": "ai_chunk",
            "in_frame": 125,
            "out_frame": 141,
            "exit_mode": "continue_to_end",
            "prompt": "Fix ending.",
            "audio_mode": "regenerate",
            "fade_in": 6,
            "fade_out": 0,
            "bypass": False,
        }
        parsed = rules.parse(json.dumps(document(
            [box("a", 141, "A.", cut=True, patches=[p_faded]), box("b", 85, "B.", cut=False)],
            requires=[patches.FEATURE],
        )))

        for context in (22, 73, 124):
            expected_ticks = timing.ticks_for_frames(context)
            fake_vae = FakeVideoVAE(fill=0.55)
            strict_avae = Strict32kAudioVAE()
            with mock.patch.object(
                chunked_encode, "encode_audio_chunked", wraps=chunked_encode.encode_audio_chunked
            ) as spy_enc:
                _, tail_a, _ = timeline_node._resolve_tail_carry(
                    self.folder, parsed, 0, seg_a, context, True, fake_vae, strict_avae
                )
            self.assertEqual(spy_enc.call_count, 1)
            self.assertEqual(spy_enc.call_args.kwargs.get("align"), "end")
            self.assertEqual(strict_avae.input_shapes, [(1, expected_ticks * 800, 2)])
            self.assertEqual(tuple(tail_a.shape), (1, 32, 2, expected_ticks))
            # Rightmost tick directly at the continuation seam must carry real audio (no zero-pad drop).
            self.assertTrue(torch.allclose(tail_a[:, :, 0, -1], torch.full((1, 32), 0.75), atol=1e-3))
            self.assertTrue(torch.allclose(tail_a[:, :, 1, -1], torch.full((1, 32), -0.50), atol=1e-3))
            self.assertTrue(torch.allclose(tail_a[:, :, 0, :], torch.full((1, 32, expected_ticks), 0.75), atol=1e-3))
            self.assertTrue(torch.allclose(tail_a[:, :, 1, :], torch.full((1, 32, expected_ticks), -0.50), atol=1e-3))

        # Direct encode_audio_chunked(align="end") checks: short waveform left-pad, long tail-slice, invalid align.
        strict_avae = Strict32kAudioVAE()
        short_wave = torch.stack([
            torch.full((20 * 800,), 0.6, dtype=torch.float32),
            torch.full((20 * 800,), -0.4, dtype=torch.float32),
        ], dim=0)
        z_short = chunked_encode.encode_audio_chunked(strict_avae, short_wave, 32000, 22, align="end")
        self.assertEqual(tuple(z_short.shape), (1, 32, 2, 37))
        self.assertTrue(torch.allclose(z_short[..., :17], torch.zeros((1, 32, 2, 17)), atol=1e-5))
        self.assertTrue(torch.allclose(z_short[:, :, 0, 17:], torch.full((1, 32, 20), 0.6), atol=1e-5))
        self.assertTrue(torch.allclose(z_short[:, :, 1, 17:], torch.full((1, 32, 20), -0.4), atol=1e-5))

        long_wave = torch.cat([
            torch.full((2, 13 * 800), 0.1, dtype=torch.float32),
            torch.full((2, 37 * 800), 0.8, dtype=torch.float32),
        ], dim=1)
        z_end = chunked_encode.encode_audio_chunked(strict_avae, long_wave, 32000, 22, align="end")
        self.assertTrue(torch.allclose(z_end, torch.full((1, 32, 2, 37), 0.8), atol=1e-5))

        with self.assertRaisesRegex(ValueError, "align"):
            chunked_encode.encode_audio_chunked(strict_avae, short_wave, 32000, 22, align="center")

        # 44.1 kHz -> 32 kHz resampling under align="end" must keep exact tick count and non-zero right seam.
        strict_avae_44k = Strict32kAudioVAE()
        n_44k = math.ceil(37 * 44100 / timing.AUDIO_TICKS_PER_SECOND) + 4410
        wave_44k = torch.stack([
            torch.full((n_44k,), 0.65, dtype=torch.float32),
            torch.full((n_44k,), -0.35, dtype=torch.float32),
        ], dim=0)
        wave_44k[:, :2000] = -0.9  # leading samples outside the trailing window
        z_44k = chunked_encode.encode_audio_chunked(strict_avae_44k, wave_44k, 44100, 22, align="end")
        self.assertEqual(strict_avae_44k.input_shapes, [(1, 37 * 800, 2)])
        self.assertEqual(tuple(z_44k.shape), (1, 32, 2, 37))
        self.assertTrue(torch.allclose(z_44k[:, :, 0, -1], torch.full((1, 32), 0.65), atol=2e-2))
        self.assertTrue(torch.allclose(z_44k[:, :, 1, -1], torch.full((1, 32), -0.35), atol=2e-2))

        # Mono-to-stereo duplication under align="end" (both (1, N) and 1D (N,) waveforms, including short left-pad).
        strict_avae_mono = Strict32kAudioVAE()
        mono_short = torch.full((1, 20 * 800), 0.55, dtype=torch.float32)
        z_mono_2d = chunked_encode.encode_audio_chunked(strict_avae_mono, mono_short, 32000, 22, align="end")
        self.assertEqual(tuple(z_mono_2d.shape), (1, 32, 2, 37))
        self.assertTrue(torch.allclose(z_mono_2d[..., :17], torch.zeros((1, 32, 2, 17)), atol=1e-5))
        self.assertTrue(torch.allclose(z_mono_2d[:, :, 0, 17:], torch.full((1, 32, 20), 0.55), atol=1e-5))
        self.assertTrue(torch.equal(z_mono_2d[:, :, 0, :], z_mono_2d[:, :, 1, :]))

        z_mono_1d = chunked_encode.encode_audio_chunked(strict_avae_mono, mono_short.squeeze(0), 32000, 22, align="end")
        self.assertTrue(torch.equal(z_mono_1d, z_mono_2d))


if __name__ == "__main__":
    unittest.main()
