"""Milestone 2 Task 5 tests: Keyframe-First Surgical Still Engine (`kind: "keyframe_chunk"`),
`shot_preview.load_patch_guide_image`, Review Focus #4 (`MiniMaxH3AddGuide` frame index calculation
and post-drop ordering), protection capstone suppression, and `check_lazy_status`."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch
from PIL import Image

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import (  # noqa: E402
    conditioning,
    latents,
    nodes,
    patches,
    protection,
    shot_preview,
    store,
    studio_pictures,
    timeline as rules,
    timeline_node,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded  # noqa: E402
from .test_patch_render_and_carry import (  # noqa: E402
    SIZE,
    FakeCoreNodes,
    FakeVideoVAE,
    RecordingClip,
    _make_latents,
    _write_segment,
)


def _write_solid_png(path, rgb=(255, 0, 0), size=(SIZE, SIZE)):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    arr = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2] = rgb
    Image.fromarray(arr, mode="RGB").save(path, format="PNG")


class M2KeyframeChunkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c-m2-keyframe-")
        self.seq_root = os.path.join(self.tmp, "sequences")
        self.input_dir = os.path.join(self.tmp, "input")
        self.output_dir = os.path.join(self.tmp, "output")
        self.temp_dir = os.path.join(self.tmp, "temp")
        for d in (self.seq_root, self.input_dir, self.output_dir, self.temp_dir):
            os.makedirs(d, exist_ok=True)
        self.folder = os.path.join(self.seq_root, "seq_kf")
        os.makedirs(self.folder, exist_ok=True)
        self._patches = [
            mock.patch.object(nodes, "sequences_root", return_value=self.seq_root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(folder_paths, "get_input_directory", return_value=self.input_dir),
            mock.patch.object(folder_paths, "get_output_directory", return_value=self.output_dir),
            mock.patch.object(folder_paths, "get_temp_directory", return_value=self.temp_dir),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        nodes.wait_full_video(self.folder, 15)
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # 1. shot_preview.load_patch_guide_image
    # ------------------------------------------------------------------
    def test_load_patch_guide_image_supports_h3_previews_and_studio_pictures_and_blocks_traversal(self):
        preview_path = os.path.join(self.output_dir, "h3_previews", "import_123.png")
        picture_path = os.path.join(self.input_dir, "pictures", "retouched.png")
        root_pic_path = os.path.join(self.input_dir, "plain.png")
        outside_path = os.path.join(self.tmp, "secret.png")
        _write_solid_png(preview_path, rgb=(255, 0, 0))
        _write_solid_png(picture_path, rgb=(0, 255, 0))
        _write_solid_png(root_pic_path, rgb=(0, 0, 255))
        _write_solid_png(outside_path, rgb=(255, 255, 0))

        preview_desc = {"filename": "import_123.png", "subfolder": "h3_previews", "type": "output"}
        picture_desc = {"filename": "retouched.png", "subfolder": "pictures", "type": "input"}
        root_pic_desc = {"filename": "plain.png", "subfolder": "", "type": "input"}

        # 1a. output/h3_previews delegates to shot_preview.load_image
        with mock.patch.object(shot_preview, "load_image", wraps=shot_preview.load_image) as spy_load:
            red = shot_preview.load_patch_guide_image(preview_desc)
            self.assertEqual(spy_load.call_count, 1)
        self.assertIsInstance(red, torch.Tensor)
        self.assertEqual(tuple(red.shape), (1, SIZE, SIZE, 3))
        self.assertGreater(float(red[..., 0].mean()), 0.95)
        self.assertLess(float(red[..., 1].mean()), 0.05)

        # 1b. Studio pictures/ validates via rules.picture_file + studio_pictures.path
        with mock.patch.object(studio_pictures, "path", wraps=studio_pictures.path) as spy_path:
            green = shot_preview.load_patch_guide_image(picture_desc)
            self.assertEqual(spy_path.call_count, 1)
        self.assertIsInstance(green, torch.Tensor)
        self.assertEqual(tuple(green.shape), (1, SIZE, SIZE, 3))
        self.assertGreater(float(green[..., 1].mean()), 0.95)
        self.assertLess(float(green[..., 0].mean()), 0.05)

        # 1c. Root-level Studio picture with empty subfolder loads cleanly
        blue = shot_preview.load_patch_guide_image(root_pic_desc)
        self.assertEqual(tuple(blue.shape), (1, SIZE, SIZE, 3))
        self.assertGreater(float(blue[..., 2].mean()), 0.95)

        # 1d. Path traversal, out-of-root, missing files, and invalid descriptors raise ValueError
        for bad in (
            {"filename": "../secret.png", "subfolder": "h3_previews", "type": "output"},
            {"filename": "../secret.png", "subfolder": "pictures", "type": "input"},
            {"filename": "secret.png", "subfolder": "..", "type": "input"},
            {"filename": "secret.png", "subfolder": "../", "type": "output"},
            {"filename": "secret.png", "subfolder": "pictures/../../", "type": "input"},
            {"filename": "secret.png", "subfolder": "/etc", "type": "input"},
            {"filename": "missing.png", "subfolder": "pictures", "type": "input"},
            {"filename": "missing.png", "subfolder": "h3_previews", "type": "output"},
            {"filename": "retouched.png", "subfolder": "pictures", "type": "unknown"},
            "../secret.png",
            None,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    shot_preview.load_patch_guide_image(bad)

    # ------------------------------------------------------------------
    # 2. Review Focus #4: MiniMaxH3AddGuide frame_idx on continuing,
    #    near-start fresh, and >362f windowed clips + validation
    # ------------------------------------------------------------------
    def test_keyframe_guide_frame_index_continuing_near_edge_and_windowed(self):
        self.assertIn("keyframe_chunk", timeline_node.H3C_Timeline.PATCH_HANDLERS)

        preview_desc = {"filename": "import_123.png", "subfolder": "h3_previews", "type": "output"}
        picture_desc = {"filename": "retouched.png", "subfolder": "pictures", "type": "input"}
        _write_solid_png(os.path.join(self.output_dir, "h3_previews", "import_123.png"), rgb=(255, 0, 0))
        _write_solid_png(os.path.join(self.input_dir, "pictures", "retouched.png"), rgb=(0, 255, 0))

        # --- Case 1: Continuing clip (ctx=39, rendered=119, total=158): [10, 40), guide_frame=22 -> frame_idx == 61 ---
        t1 = "2026-11-30T01:00:01"
        t2 = "2026-11-30T01:02:00"
        seg_a_v, seg_a_a = _make_latents(124, pattern=True)
        seg_b_v, seg_b_a = _make_latents(158, pattern=True)  # 39 ctx + 119 rendered
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=seg_a_v, audio_latent=seg_a_a,
        )
        seg_b = _write_segment(
            self.folder, "seg_0002", coded(119, 1, SIZE), 0.3, created=t2, index=2, box_id="b",
            context_frames=39, video_latent=seg_b_v, audio_latent=seg_b_a,
            extra={"carried_from": t1},
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_kf", "segments": [seg_a, seg_b], "takes": []})

        p_cont = {
            "id": "p_cont",
            "kind": "keyframe_chunk",
            "in_frame": 10,
            "out_frame": 40,
            "exit_mode": "keep_ending",
            "prompt": "Keep @chunk scene; match retouched pose.",
            "audio_mode": "keep_original",
            "ref_mode": "video_ref",
            "guide_frame": 22,
            "keyframe_image": preview_desc,
            "bypass": False,
            "seed": 5150,
        }
        doc_cont = document(
            [box("a", 124, "Clip A.", cut=True), box("b", 119, "Clip B.", cut=False, patches=[p_cont])],
            requires=[patches.FEATURE],
        )
        doc_cont["render_patch"] = "p_cont"

        events = []
        fake_core = FakeCoreNodes()
        orig_ref2v = fake_core.MiniMaxH3ReferenceToVideo.execute
        orig_guide = fake_core.MiniMaxH3AddGuide.execute
        stale_sentinel = torch.full((1, SIZE, SIZE, 3), 0.25)

        def ref2v_with_existing_keyframes(*args, **kwargs):
            out = orig_ref2v(*args, **kwargs)
            cond, lat = out.args
            # Inject keyframes in prefix (5), at target frame_idx (61), and in suffix (100) to verify
            # drop_guides_before strips prefix/suffix AND _render_keyframe_chunk_patch replaces 61 after drop.
            seeded = [
                [
                    emb,
                    {
                        **meta,
                        "minimax_keyframes": [
                            {"resolved_frame_index": 5, "image": stale_sentinel},
                            {"resolved_frame_index": 61, "image": stale_sentinel},
                            {"resolved_frame_index": 100, "image": stale_sentinel},
                        ],
                    },
                ]
                for emb, meta in cond
            ]
            from comfy_api.latest import io as comfy_io
            return comfy_io.NodeOutput(seeded, lat)

        def recording_guide(positive, latent, frame_idx, vae=None, audio_vae=None, image=None, audio=None):
            events.append(("add_guide", frame_idx))
            return orig_guide(positive, latent, frame_idx, vae=vae, audio_vae=audio_vae, image=image, audio=audio)

        orig_drop = latents.drop_guides_before

        def recording_drop(cond, frame, end_frame=None):
            events.append(("drop_guides", frame, end_frame))
            return orig_drop(cond, frame, end_frame)

        fake_vae = FakeVideoVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core), \
                mock.patch.object(fake_core.MiniMaxH3ReferenceToVideo, "execute", side_effect=ref2v_with_existing_keyframes), \
                mock.patch.object(fake_core.MiniMaxH3AddGuide, "execute", side_effect=recording_guide), \
                mock.patch.object(latents, "drop_guides_before", side_effect=recording_drop):
            out_cont = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=fake_vae,
                name="seq_kf",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_cont),
            )

        pos_c, _, lat_c, seg_c, seed_c, prompt_c, _ = out_cont.args
        self.assertEqual(seed_c, 5150)
        self.assertEqual(prompt_c, "Keep <Video 1> scene; match retouched pose.")
        self.assertEqual(len(fake_core.ref2v_calls), 1)
        self.assertEqual(len(fake_core.guide_calls), 1)
        self.assertEqual(fake_core.guide_calls[0]["frame_idx"], 61)
        self.assertEqual(tuple(fake_core.guide_calls[0]["image"].shape), (1, SIZE, SIZE, 3))
        self.assertGreater(float(fake_core.guide_calls[0]["image"][..., 0].mean()), 0.95)
        # MiniMaxH3AddGuide MUST execute strictly AFTER prefix and suffix drop_guides_before
        drop_positions = [i for i, e in enumerate(events) if e[0] == "drop_guides"]
        guide_positions = [i for i, e in enumerate(events) if e[0] == "add_guide"]
        self.assertTrue(drop_positions)
        self.assertEqual(len(guide_positions), 1)
        self.assertGreater(guide_positions[0], max(drop_positions))
        # Returned positive conditioning retains ONLY the new guide at 61 (prefix 5, suffix 100, and old 61 removed)
        kfs = pos_c[0][1].get("minimax_keyframes", [])
        self.assertEqual([kf["resolved_frame_index"] for kf in kfs], [61])
        self.assertGreater(float(kfs[0]["image"][..., 0].mean()), 0.95)
        # Binary masks (zero fractional values), Arm A metadata + keyframe_chunk metadata
        vm_c, am_c = lat_c["noise_mask"].tensors
        self.assertFalse(bool(((vm_c > 0.0) & (vm_c < 1.0)).any()))
        self.assertFalse(bool(((am_c > 0.0) & (am_c < 1.0)).any()))
        self.assertEqual(seg_c.get("base_take"), t2)
        self.assertEqual(seg_c.timeline["patch_kind"], "keyframe_chunk")
        self.assertEqual(seg_c.timeline["guide_frame"], 22)
        self.assertEqual(fake_vae.encode_calls, 0)

        # --- Case 2: Fresh near-start clamp (ctx=0, rendered=124): [0, 20), guide_frame=2 -> frame_idx == 2 ---
        # Also exercise Studio pictures/ descriptor and [:1] slicing of multi-frame tensors!
        p_near = {
            "id": "p_near",
            "kind": "keyframe_chunk",
            "in_frame": 0,
            "out_frame": 20,
            "exit_mode": "keep_ending",
            "prompt": "Keep @chunk opening; adjust hand.",
            "audio_mode": "keep_original",
            "ref_mode": "video_ref",
            "guide_frame": 2,
            "keyframe_image": picture_desc,
            "bypass": False,
        }
        doc_near = document(
            [box("a", 124, "Clip A.", cut=True, patches=[p_near])],
            requires=[patches.FEATURE],
        )
        doc_near["render_patch"] = "p_near"

        fake_core_near = FakeCoreNodes()
        multi_frame_green = torch.zeros((3, SIZE, SIZE, 3), dtype=torch.float32)
        multi_frame_green[0, ..., 1] = 1.0
        multi_frame_green[1:, ..., 2] = 1.0
        with mock.patch.object(conditioning, "_core", return_value=fake_core_near), \
                mock.patch.object(shot_preview, "load_patch_guide_image", return_value=multi_frame_green):
            out_near = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                name="seq_kf",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_near),
            )
        pos_n, _, lat_n, seg_n, _, _, _ = out_near.args
        self.assertEqual(len(fake_core_near.guide_calls), 1)
        self.assertEqual(fake_core_near.guide_calls[0]["frame_idx"], 2)
        self.assertEqual(tuple(fake_core_near.guide_calls[0]["image"].shape), (1, SIZE, SIZE, 3))
        self.assertGreater(float(fake_core_near.guide_calls[0]["image"][..., 1].mean()), 0.95)
        self.assertEqual([kf["resolved_frame_index"] for kf in pos_n[0][1]["minimax_keyframes"]], [2])
        self.assertEqual(seg_n.timeline["patch_kind"], "keyframe_chunk")
        self.assertEqual(seg_n.timeline["guide_frame"], 2)
        self.assertFalse(seg_n.timeline["patch_window"]["has_prefix_pin"])
        vm_n, am_n = lat_n["noise_mask"].tensors
        self.assertFalse(bool(((vm_n > 0.0) & (vm_n < 1.0)).any()))
        self.assertFalse(bool(((am_n > 0.0) & (am_n < 1.0)).any()))

        # --- Case 3: Windowed >362f (ctx=39, rendered=498, grid total=549): [200, 240), guide_frame=215 ---
        t_long = "2026-11-30T01:05:00"
        long_v, long_a = _make_latents(549, pattern=True)  # 17*32 + 5 = 549 >= 39 + 498
        seg_long = _write_segment(
            self.folder, "seg_0003", coded(498, 2, SIZE), 0.2, created=t_long, index=3, box_id="c",
            context_frames=39, played=498, video_latent=long_v, audio_latent=long_a,
        )
        store.write_manifest(
            self.folder, {"version": 1, "name": "seq_kf", "segments": [seg_a, seg_b, seg_long], "takes": []}
        )

        p_win = {
            "id": "p_win",
            "kind": "keyframe_chunk",
            "in_frame": 200,
            "out_frame": 240,
            "exit_mode": "keep_ending",
            "prompt": "Keep @chunk hallway; sharpen face.",
            "audio_mode": "keep_original",
            "ref_mode": "video_ref",
            "guide_frame": 215,
            "keyframe_image": picture_desc,
            "bypass": False,
        }
        doc_win = document(
            [
                box("a", 124, "A.", cut=True),
                box("b", 119, "B.", cut=False),
                box("c", 498, "Long C.", cut=False, patches=[p_win]),
            ],
            requires=[patches.FEATURE],
            max_frames=549,
        )
        doc_win["render_patch"] = "p_win"

        fake_core_win = FakeCoreNodes()
        with mock.patch.object(conditioning, "_core", return_value=fake_core_win):
            out_win = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                name="seq_kf",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_win),
            )
        pos_w, _, _, seg_w, _, _, _ = out_win.args
        win_meta = seg_w.timeline["patch_window"]
        self.assertFalse(win_meta["is_full_clip"])
        self.assertGreater(win_meta["output_start_l"], 0)
        expected_idx = (39 + 215) - win_meta["output_start_l"]
        self.assertEqual(len(fake_core_win.guide_calls), 1)
        self.assertEqual(fake_core_win.guide_calls[0]["frame_idx"], expected_idx)
        self.assertEqual([kf["resolved_frame_index"] for kf in pos_w[0][1]["minimax_keyframes"]], [expected_idx])
        self.assertEqual(seg_w.timeline["patch_kind"], "keyframe_chunk")
        self.assertEqual(seg_w.timeline["guide_frame"], 215)

        # --- Case 4: Missing keyframe_image or guide_frame outside [in_frame, out_frame) raises ValueError ---
        p_missing = {
            "id": "p_missing",
            "kind": "keyframe_chunk",
            "in_frame": 10,
            "out_frame": 40,
            "exit_mode": "keep_ending",
            "prompt": "Keep @chunk scene.",
            "guide_frame": 22,
            "bypass": False,
        }
        doc_missing = document(
            [box("a", 124, "A.", cut=True), box("b", 119, "B.", cut=False, patches=[p_missing])],
            requires=[patches.FEATURE],
        )
        doc_missing["render_patch"] = "p_missing"
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            with self.assertRaisesRegex(
                ValueError,
                r"generate or upload a guide still image before rendering this keyframe patch",
            ):
                timeline_node.H3C_Timeline.execute(
                    clip=RecordingClip(),
                    vae=FakeVideoVAE(),
                    name="seq_kf",
                    width=SIZE,
                    height=SIZE,
                    context_frames=39,
                    carry_audio=True,
                    timeline=json.dumps(doc_missing),
                )

        # guide_frame outside [in_frame, out_frame) via execute (parse_patches) AND direct handler call
        for bad_gf in (9, 40):
            p_bad_gf = {**p_cont, "id": f"p_bad_{bad_gf}", "guide_frame": bad_gf}
            doc_bad_gf = document(
                [box("a", 124, "A.", cut=True), box("b", 119, "B.", cut=False, patches=[p_bad_gf])],
                requires=[patches.FEATURE],
            )
            doc_bad_gf["render_patch"] = p_bad_gf["id"]
            with self.assertRaises(ValueError):
                timeline_node.H3C_Timeline.execute(
                    clip=RecordingClip(),
                    vae=FakeVideoVAE(),
                    name="seq_kf",
                    width=SIZE,
                    height=SIZE,
                    context_frames=39,
                    carry_audio=True,
                    timeline=json.dumps(doc_bad_gf),
                )
            # Direct handler call bypassing parse_patches must also reject out-of-range guide_frame
            parsed_valid = rules.parse(json.dumps(doc_cont))
            with self.assertRaises(ValueError):
                timeline_node.H3C_Timeline._render_keyframe_chunk_patch(
                    1,
                    p_bad_gf,
                    parsed_valid,
                    name="seq_kf",
                    folder=self.folder,
                    manifest=store.load_manifest(self.folder),
                    by_index={1: seg_a, 2: seg_b},
                    is_done=lambda *a: True,
                    known={"width": SIZE, "height": SIZE, "context_frames": 39, "carry_audio": True,
                           "audio_context_frames": 0},
                    ref_image_size="match",
                    complete=True,
                    media=lambda *a: ({}, {}),
                    clip=RecordingClip(),
                    vae=FakeVideoVAE(),
                    audio_vae=None,
                    negative=None,
                )

    # ------------------------------------------------------------------
    # 3. Continuity protection active with capstone suppressed (ready)
    #    & safe skip on near-start fresh clips (no crash)
    # ------------------------------------------------------------------
    def test_keyframe_chunk_keeps_continuity_protection_active_with_capstone_suppressed(self):
        preview_desc = {"filename": "import_123.png", "subfolder": "h3_previews", "type": "output"}
        _write_solid_png(os.path.join(self.output_dir, "h3_previews", "import_123.png"), rgb=(200, 100, 50))

        t1 = "2026-11-30T01:00:01"
        base_v, base_a = _make_latents(124, pattern=True)
        seg_a = _write_segment(
            self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a",
            video_latent=base_v, audio_latent=base_a,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_kf", "segments": [seg_a], "takes": []})

        # 3a. Prefixed keyframe_chunk with continue_to_end (no suffix pin -> Arm A leaves capstone unsuppressed,
        #     keyframe_chunk MUST suppress capstone while keeping statistical protection active!)
        for exit_mode in ("continue_to_end", "keep_ending"):
            with self.subTest(exit_mode=exit_mode):
                p_kf = {
                    "id": f"p_{exit_mode}",
                    "kind": "keyframe_chunk",
                    "in_frame": 39,
                    "out_frame": 85,
                    "exit_mode": exit_mode,
                    "prompt": "Keep @chunk kitchen; turn head toward window.",
                    "audio_mode": "keep_original",
                    "ref_mode": "video_ref",
                    "guide_frame": 50,
                    "keyframe_image": preview_desc,
                    "bypass": False,
                }
                doc = document([box("a", 124, "Kitchen.", cut=True, patches=[p_kf])], requires=[patches.FEATURE])
                doc["render_patch"] = p_kf["id"]
                with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
                    out = timeline_node.H3C_Timeline.execute(
                        clip=RecordingClip(),
                        vae=FakeVideoVAE(),
                        name="seq_kf",
                        width=SIZE,
                        height=SIZE,
                        context_frames=39,
                        carry_audio=True,
                        timeline=json.dumps(doc),
                    )
                _, _, latent, seg, _, _, _ = out.args
                self.assertIsNone(protection.passthrough_reason(seg))
                self.assertEqual(seg.protection_source["status"], "ready")
                self.assertEqual(
                    seg.protection_source["capstone_suppressed"],
                    "Patch keyframe guide owns the target pose.",
                )
                front, back, descriptor = protection.load_anchors(seg)
                self.assertTrue(torch.equal(front, base_v[:, :, :1]))
                self.assertIsNone(back)
                self.assertEqual(descriptor["capstone_suppressed"], "Patch keyframe guide owns the target pose.")
                _, originals = protection.prepare_latent(latent, seg, front)
                self.assertEqual(originals.shape[2], 12)

        # 3b. Near-start fresh clip with keep_ending (suffix pin only): prefixless protection stays active
        #     and keyframe guide still owns capstone suppression.
        p_near = {
            "id": "p_near_active",
            "kind": "keyframe_chunk",
            "in_frame": 0,
            "out_frame": 20,
            "exit_mode": "keep_ending",
            "prompt": "Keep @chunk opening.",
            "guide_frame": 2,
            "keyframe_image": preview_desc,
            "bypass": False,
        }
        doc_near = document([box("a", 124, "Kitchen.", cut=True, patches=[p_near])], requires=[patches.FEATURE])
        doc_near["render_patch"] = "p_near_active"
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            out_near = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                name="seq_kf",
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
        self.assertEqual(
            seg_near.protection_source["capstone_suppressed"],
            "Patch keyframe guide owns the target pose.",
        )
        self.assertIsNone(protection.passthrough_reason(seg_near))
        front_n, back_n, desc_n = protection.load_anchors(seg_near)
        self.assertTrue(torch.equal(front_n, base_v[:, :, :1]))
        self.assertIsNone(back_n)
        self.assertEqual(desc_n["mode"], "patch_prefixless")
        self.assertIs(desc_n["has_prefix_pin"], False)
        self.assertEqual(desc_n["capstone_suppressed"], "Patch keyframe guide owns the target pose.")
        prepared_n, originals_n = protection.prepare_latent(lat_near, seg_near, front_n)
        self.assertIsNone(originals_n)
        self.assertIn("noise_mask", prepared_n)

        # 3c. Near-start fresh clip with regenerate_tail & no spatial mask (no pins at all -> skip): passes through
        p_near_skip = {
            **p_near,
            "id": "p_near_skip",
            "exit_mode": "regenerate_tail",
        }
        doc_skip = document([box("a", 124, "Kitchen.", cut=True, patches=[p_near_skip])], requires=[patches.FEATURE])
        doc_skip["render_patch"] = "p_near_skip"
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            out_skip = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                name="seq_kf",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc_skip),
            )
        _, _, lat_skip, seg_skip, _, _, _ = out_skip.args
        self.assertEqual(seg_skip.protection_source["status"], "skip")
        self.assertIsNotNone(protection.passthrough_reason(seg_skip))
        fake_model = object()
        prot_out = protection.H3C_ContinuityProtection.execute(fake_model, lat_skip, seg_skip)
        self.assertIs(prot_out.args[0], fake_model)
        self.assertIs(prot_out.args[1], lat_skip)

    # ------------------------------------------------------------------
    # 4. H3C_Timeline.check_lazy_status resolves mentions on keyframe_chunk
    # ------------------------------------------------------------------
    def test_check_lazy_status_handles_keyframe_chunk_like_ai_chunk(self):
        p_kf = {
            "id": "p_kf_lazy",
            "kind": "keyframe_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "exit_mode": "keep_ending",
            "prompt": "Match @chunk lighting with @image1 face and @video_audio1 sound.",
            "guide_frame": 50,
            "keyframe_image": {"filename": "import_123.png", "subfolder": "h3_previews", "type": "output"},
            "bypass": False,
        }
        doc = document(
            [box("a", 124, "Uses @image2 and @audio2.", cut=True, patches=[p_kf])],
            requires=[patches.FEATURE],
        )
        doc["render_patch"] = "p_kf_lazy"

        needed = timeline_node.H3C_Timeline.check_lazy_status(
            timeline=json.dumps(doc),
            images={"image1": (None, "images.image1"), "image2": (None, "images.image2")},
            audios={"audio1": (None, "audios.audio1"), "audio2": (None, "audios.audio2")},
            videos={"video1": (None, "videos.video1"), "video2": (None, "videos.video2")},
            video_audios={"video_audio1": (None, "video_audios.video_audio1")},
        )
        self.assertEqual(
            set(needed),
            {"images.image1", "videos.video1", "video_audios.video_audio1"},
        )

    # ------------------------------------------------------------------
    # 5. Final Review I2 & M6: patch-only Studio Picture on keyframe_chunk & h3_previews/ trailing slash
    # ------------------------------------------------------------------
    def test_final_review_i2_and_m6_keyframe_patch_only_studio_picture_and_h3_previews_trailing_slash(self):
        # M6: trailing slash on h3_previews/ normalizes and loads cleanly
        preview_path = os.path.join(self.output_dir, "h3_previews", "import_slash.png")
        _write_solid_png(preview_path, rgb=(12, 200, 90))
        slash_desc = {"filename": "import_slash.png", "subfolder": "h3_previews/", "type": "output"}
        parsed_list = patches.parse_patches({
            "frames": 124,
            "patches": [{
                "id": "pkf_slash",
                "kind": "keyframe_chunk",
                "in_frame": 39,
                "out_frame": 85,
                "guide_frame": 60,
                "keyframe_image": slash_desc,
            }],
        })
        self.assertEqual(parsed_list[0]["keyframe_image"]["subfolder"], "h3_previews")
        loaded = shot_preview.load_patch_guide_image(slash_desc)
        self.assertEqual(tuple(loaded.shape), (1, SIZE, SIZE, 3))

        # I2: keyframe_chunk mentioning a Studio Picture (@image17) NOT mentioned in parent box prompt loads cleanly
        pic_path = os.path.join(self.input_dir, "pictures", "badge.png")
        _write_solid_png(pic_path, rgb=(240, 180, 40))
        t1 = "2026-11-30T04:00:01"
        base_entry = _write_segment(self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_kf", "segments": [base_entry], "takes": []})

        p_kf = {
            "id": "p_kf_pic",
            "kind": "keyframe_chunk",
            "in_frame": 39,
            "out_frame": 85,
            "guide_frame": 60,
            "prompt": "In @chunk, place the badge from @image17 onto the jacket.",
            "keyframe_image": slash_desc,
            "bypass": False,
        }
        doc = document(
            [box("a", 124, "Plain jacket shot with no image refs.", cut=True, patches=[p_kf])],
            requires=[patches.FEATURE],
            pictures=[{"slot": "image17", "title": "Badge", "file": {"filename": "badge.png", "subfolder": "pictures", "type": "input"}}],
        )
        doc["render_patch"] = "p_kf_pic"
        fake_core = FakeCoreNodes()
        clip = RecordingClip()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=clip,
                vae=FakeVideoVAE(),
                name="seq_kf",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, _, _, _, prompt, _ = out.args
        self.assertEqual(prompt, "In <Video 1>, place the badge from <Picture 1> onto the jacket.")
        self.assertEqual([item["type"] for item in clip.calls[0]["ref_items"]], ["image", "video"])
        self.assertEqual(len(fake_core.guide_calls), 1)

    def test_multi_anchor_keyframe_guides_injected_in_ascending_order_and_recorded(self):
        img1 = {"filename": "guide_1.png", "subfolder": "h3_previews", "type": "output"}
        img2 = {"filename": "guide_2.png", "subfolder": "pictures", "type": "input"}
        _write_solid_png(os.path.join(self.output_dir, "h3_previews", "guide_1.png"), rgb=(255, 0, 0))
        _write_solid_png(os.path.join(self.input_dir, "pictures", "guide_2.png"), rgb=(0, 255, 0))

        t1 = "2026-11-30T05:00:01"
        base_entry = _write_segment(self.folder, "seg_0001", coded(124, 0, SIZE), 0.2, created=t1, index=1, box_id="a")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_kf", "segments": [base_entry], "takes": []})

        p_multi = {
            "id": "p_multi",
            "kind": "keyframe_chunk",
            "in_frame": 20,
            "out_frame": 80,
            "prompt": "Smooth motion between both retouched poses.",
            "keyframe_guides": [
                {"frame": 65, "image": img2, "retouch_prompt": "Pose 2"},
                {"frame": 45, "image": None, "retouch_prompt": "No image yet"},
                {"frame": 30, "image": img1, "retouch_prompt": "Pose 1"},
            ],
            "bypass": False,
        }
        doc = document(
            [box("a", 124, "Base clip.", cut=True, patches=[p_multi])],
            requires=[patches.FEATURE],
        )
        doc["render_patch"] = "p_multi"
        fake_core = FakeCoreNodes()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                name="seq_kf",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, _, seg, _, _, info = out.args
        self.assertEqual([c["frame_idx"] for c in fake_core.guide_calls], [30, 65])
        self.assertGreater(float(fake_core.guide_calls[0]["image"][..., 0].mean()), 0.95)
        self.assertGreater(float(fake_core.guide_calls[1]["image"][..., 1].mean()), 0.95)
        self.assertEqual(seg.timeline["guide_frame"], 30)
        self.assertEqual(seg.timeline["guide_frames"], [30, 65])
        self.assertEqual(seg.patch_meta["guide_frames"], [30, 65])
        self.assertIn("30 (index 30)", info)
        self.assertIn("65 (index 65)", info)


if __name__ == "__main__":
    unittest.main()
