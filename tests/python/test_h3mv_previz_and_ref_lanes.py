import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch

from h3_continuity import dialogue, reference_lanes, timed_text, timeline as rules, timeline_node

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACK_DIR = os.path.join(ROOT, "packages", "ComfyUI-H3-MusicVideo")
if PACK_DIR not in sys.path:
    sys.path.insert(0, PACK_DIR)

from h3_music_video import bvh as h3mv_bvh  # noqa: E402
from h3_music_video import extension as h3mv_ext  # noqa: E402
from h3_music_video import face_author as h3mv_face_author  # noqa: E402
from h3_music_video import nodes as h3mv_nodes  # noqa: E402
from h3_music_video import pose as h3mv_pose  # noqa: E402
from h3_music_video import previz3d as h3mv_previz  # noqa: E402
from h3_music_video import routes as h3mv_routes  # noqa: E402


SAMPLE_MIXAMO_BVH = """HIERARCHY
ROOT mixamorig:Hips
{
  OFFSET 0.0 95.0 0.0
  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
  JOINT mixamorig:Spine2
  {
    OFFSET 0.0 38.0 0.0
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT mixamorig:Head
    {
      OFFSET 0.0 30.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      End Site
      {
        OFFSET 0.0 16.0 0.0
      }
    }
    JOINT mixamorig:LeftArm
    {
      OFFSET 18.0 8.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      JOINT mixamorig:LeftForeArm
      {
        OFFSET 26.0 0.0 0.0
        CHANNELS 3 Zrotation Xrotation Yrotation
        JOINT mixamorig:LeftHand
        {
          OFFSET 24.0 0.0 0.0
          CHANNELS 3 Zrotation Xrotation Yrotation
          End Site
          {
            OFFSET 8.0 0.0 0.0
          }
        }
      }
    }
    JOINT mixamorig:RightArm
    {
      OFFSET -18.0 8.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      JOINT mixamorig:RightForeArm
      {
        OFFSET -26.0 0.0 0.0
        CHANNELS 3 Zrotation Xrotation Yrotation
        JOINT mixamorig:RightHand
        {
          OFFSET -24.0 0.0 0.0
          CHANNELS 3 Zrotation Xrotation Yrotation
          End Site
          {
            OFFSET -8.0 0.0 0.0
          }
        }
      }
    }
  }
  JOINT mixamorig:LeftUpLeg
  {
    OFFSET 11.0 -4.0 0.0
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT mixamorig:LeftLeg
    {
      OFFSET 0.0 -44.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      JOINT mixamorig:LeftFoot
      {
        OFFSET 0.0 -45.0 0.0
        CHANNELS 3 Zrotation Xrotation Yrotation
        End Site
        {
          OFFSET 0.0 -6.0 12.0
        }
      }
    }
  }
  JOINT mixamorig:RightUpLeg
  {
    OFFSET -11.0 -4.0 0.0
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT mixamorig:RightLeg
    {
      OFFSET 0.0 -44.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      JOINT mixamorig:RightFoot
      {
        OFFSET 0.0 -45.0 0.0
        CHANNELS 3 Zrotation Xrotation Yrotation
        End Site
        {
          OFFSET 0.0 -6.0 12.0
        }
      }
    }
  }
}
MOTION
Frames: 15
Frame Time: 0.0333333
""" + "\n".join(
    f"{i * 1.5:.2f} 95.0 0.0 0 0 {i * 3.0:.1f} " + " ".join(["0"] * 42)
    for i in range(15)
)


class FakeRequest:
    def __init__(self, *, query=None, body=None):
        self.query = query or {}
        self._body = body

    async def json(self):
        return self._body


class H3MusicVideoPrevizAndRefLanesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3mv-previz-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_previz_renders_both_mannequin_and_skeleton_modes_with_distinct_performer_colors(self):
        base_spec = {
            "frames": 24,
            "width": 512,
            "height": 288,
            "bpm": 120.0,
            "performers": [
                {"id": "p1", "image_slot": "image1", "color": "cyan", "position": [-0.75, 0.0, 0.0], "dance_move": "chorus_arms_wave"},
                {"id": "p2", "image_slot": "image2", "color": "magenta", "position": [0.75, 0.0, 0.0], "dance_move": "hip_hop_bounce"},
            ],
            "camera": {"preset": "medium_front"},
        }
        man_res = h3mv_previz.render_previz_stage({**base_spec, "render_mode": "mannequin"})
        skel_res = h3mv_previz.render_previz_stage({**base_spec, "render_mode": "skeleton"})

        self.assertEqual(tuple(man_res["images"].shape), (24, 288, 512, 3))
        self.assertEqual(tuple(skel_res["images"].shape), (24, 288, 512, 3))
        self.assertIn("cyan mannequin = @image1", man_res["directive"])
        self.assertIn("magenta mannequin = @image2", man_res["directive"])
        self.assertIn("cyan skeleton = @image1", skel_res["directive"])
        self.assertIn("magenta skeleton = @image2", skel_res["directive"])

        # Solid 3D mannequins cover significantly more lit pixels than thin skeleton lines.
        man_lit = float((man_res["images"][0].max(dim=-1).values > 0.25).float().mean().item())
        skel_lit = float((skel_res["images"][0].max(dim=-1).values > 0.25).float().mean().item())
        self.assertGreater(man_lit, skel_lit * 1.8)

        # Left half should contain Cyan (high G+B, low R); right half should contain Magenta (high R+B, low G).
        frame0 = man_res["images"][0].numpy()
        left_half = frame0[:, :256, :]
        right_half = frame0[:, 256:, :]
        cyan_px = np.sum((left_half[..., 1] > 0.5) & (left_half[..., 2] > 0.5) & (left_half[..., 0] < 0.35))
        magenta_px = np.sum((right_half[..., 0] > 0.5) & (right_half[..., 2] > 0.35) & (right_half[..., 1] < 0.35))
        self.assertGreater(int(cyan_px), 50)
        self.assertGreater(int(magenta_px), 50)

        # Animation moves across frames (frame 0 != frame 12).
        self.assertGreater((man_res["images"][0] - man_res["images"][12]).abs().mean().item(), 0.005)
        self.assertGreater((skel_res["images"][0] - skel_res["images"][12]).abs().mean().item(), 0.001)

    def test_bvh_mixamo_parse_resample_24fps_and_render(self):
        parsed = h3mv_bvh.bvh_to_joint_frames(SAMPLE_MIXAMO_BVH, target_fps=24.0)
        # 15 frames @ 30fps -> 12 frames @ 24fps CFR
        self.assertEqual(parsed["frames"], 12)
        self.assertEqual(parsed["joint_frames"].shape, (12, len(h3mv_bvh.CANONICAL_JOINTS), 3))
        self.assertIn("pelvis", parsed["mapped_joints"])
        self.assertIn("l_shoulder", parsed["mapped_joints"])
        self.assertIn("r_ankle", parsed["mapped_joints"])
        # Pelvis translated across frames in BVH motion.
        self.assertGreater(float(abs(parsed["joint_frames"][-1, 0, 0] - parsed["joint_frames"][0, 0, 0])), 0.05)

        # Render directly through H3MV_PrevizStage3D node in skeleton mode with BVH text.
        node_out = h3mv_nodes.H3MV_PrevizStage3D.execute(
            render_mode="skeleton",
            frames=12,
            width=256,
            height=160,
            bvh_text=SAMPLE_MIXAMO_BVH,
        )
        self.assertEqual(tuple(node_out.args[0].shape), (12, 160, 256, 3))
        self.assertGreater(node_out.args[0].max().item(), 0.8)

        with self.assertRaises(ValueError):
            h3mv_bvh.parse_bvh("not a bvh file")

    def test_face_expression_authoring_couples_to_clip_local_lyrics(self):
        # Lyric active strictly from 1.0s (frame 24) to 2.0s (frame 48); silent on frames 0..20.
        spec = {
            "preset": "intense_singing",
            "frames": 60,
            "width": 256,
            "height": 192,
            "bpm": 120.0,
            "jaw_open": 0.75,
            "couple_lyrics": True,
            "lyric_cues": [{"start_ms": 1000, "end_ms": 2000, "text": "Feel the neon beat tonight"}],
        }
        res = h3mv_face_author.render_authored_face_sequence(spec)
        self.assertEqual(tuple(res["face_images"].shape), (60, 192, 256, 3))
        self.assertTrue(res["metadata"]["coupled_lyrics"])

        # During silent intro (frames 0..18), jaw stays cleanly closed (~0.02).
        silent_max = max(f["mouth_open"] for f in res["frames"][:18])
        # During active lyric span (frames 26..44), jaw opens expressively.
        active_max = max(f["mouth_open"] for f in res["frames"][26:44])
        self.assertLessEqual(silent_max, 0.05)
        self.assertGreater(active_max, 0.35)

        # Verify color-coded MediaPipe landmarks rendered on crisp black background (cyan oval + magenta lips).
        f30 = res["face_images"][30].numpy()
        self.assertLess(float(f30[0, 0].max()), 0.01)  # pure black corner
        magenta_lips = np.sum((f30[..., 0] > 0.7) & (f30[..., 2] > 0.4) & (f30[..., 1] < 0.45))
        cyan_oval = np.sum((f30[..., 1] > 0.6) & (f30[..., 2] > 0.6) & (f30[..., 0] < 0.25))
        self.assertGreater(int(magenta_lips), 15)
        self.assertGreater(int(cyan_oval), 20)

    def test_auto_referenced_lanes_below_empty_clips_slice_videos_and_inject_prompts(self):
        # Bake a 48-frame mannequin pose video (@video1) and a 48-frame face video (@video2) into fake output dir.
        with mock.patch("folder_paths.get_output_directory", return_value=self.tmp), \
             mock.patch("folder_paths.get_directory_by_type", side_effect=lambda t: self.tmp if t == "output" else self.tmp):
            pose_saved = h3mv_previz.render_and_save_previz(
                {
                    "render_mode": "mannequin",
                    "frames": 48,
                    "width": 160,
                    "height": 128,
                    "performers": [
                        {"id": "p1", "image_slot": "image1", "color": "cyan", "dance_move": "hip_hop_bounce"},
                    ],
                },
                sequence_name="mv_auto_test",
                clip_name="chorus_pose",
            )
            face_saved = h3mv_face_author.render_and_save_face_author(
                {"preset": "intense_singing", "frames": 48, "width": 160, "height": 128},
                sequence_name="mv_auto_test",
                clip_name="chorus_face",
            )

            # Empty H3 clips (prompt: "") placed ABOVE the @video1 Pose and @video2 Face lanes!
            tl_data = {
                "version": 1,
                "workspace_mode": "music_video",
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 22, "seed": 1, "cut": True, "prompt": ""},
                    {"id": "b2", "frames": 22, "seed": 2, "cut": True, "prompt": ""},
                ],
                "reference_lanes": [
                    {
                        "id": "rl_pose_1",
                        "slot": "video1",
                        "kind": "pose",
                        "start": 0,
                        "frames": 44,
                        "source_start": 0,
                        "render_mode": "mannequin",
                        "file": pose_saved["file"],
                        "performers": [{"slot": "image1", "color": "cyan", "label": "Lead"}],
                        "auto_prompt": True,
                        "enabled": True,
                    },
                    {
                        "id": "rl_face_1",
                        "slot": "video2",
                        "kind": "face",
                        "start": 22,
                        "frames": 22,
                        "source_start": 0,
                        "render_mode": "face_mesh",
                        "file": face_saved["file"],
                        "auto_prompt": True,
                        "enabled": True,
                    },
                ],
            }
            parsed = rules.parse(json.dumps(tl_data))

            # Clip 1 (frames 0..22): auto-receives @video1 mannequin directive (NO @video2 since face lane starts at 22!).
            p1 = rules.assemble_prompt(parsed, 0)
            self.assertIn("@video1", p1)
            self.assertIn("cyan mannequin = @image1", p1)
            self.assertNotIn("@video2", p1)

            # Clip 2 (frames 22..44): auto-receives BOTH @video1 AND @video2 even with an EMPTY prompt!
            p2 = rules.assemble_prompt(parsed, 1)
            self.assertIn("@video1", p2)
            self.assertIn("@video2", p2)
            self.assertTrue(reference_lanes.has_active_face_lane(parsed, 1))
            self.assertFalse(reference_lanes.has_active_face_lane(parsed, 0))

            # box_media automatically time-slices video1 (frames 22..44) and video2 (frames 0..22 of face clip) for Clip 2!
            dummy_img = torch.zeros((1, 128, 160, 3), dtype=torch.float32)
            box2_images, _ = timeline_node.box_media(parsed, 1, 39, {"image1": dummy_img}, {}, {}, {})
            self.assertIn("video1", box2_images)
            self.assertIn("video2", box2_images)
            self.assertEqual(tuple(box2_images["video1"].shape), (22, 128, 160, 3))
            self.assertEqual(tuple(box2_images["video2"].shape), (22, 128, 160, 3))

            # plan_box succeeds on EMPTY Clip 2 and wires ref2va with <Picture 1>, <Video 1>, <Video 2>!
            plan2 = rules.plan_box(parsed, 1, 39, True, 160, 128, "match", box2_images, {})
            self.assertEqual(plan2.slots.mode, "ref2va")
            self.assertEqual(plan2.slots.video_inputs, ["video1", "video2"])
            self.assertIn("<Video 1>", plan2.prompt)
            self.assertIn("<Video 2>", plan2.prompt)

            # Switching render_mode from mannequin -> skeleton MUST change layout_key!
            key_man = rules.layout_key(parsed, 1, 39)
            tl_skel = json.loads(json.dumps(tl_data))
            tl_skel["reference_lanes"][0]["render_mode"] = "skeleton"
            parsed_skel = rules.parse(json.dumps(tl_skel))
            key_skel = rules.layout_key(parsed_skel, 1, 39)
            self.assertNotEqual(key_man, key_skel)

    def test_audio_synced_whisper_lyrics_inject_clip_local_timestamps_and_follow_audio_trim(self):
        # 10 clips of 96 frames (4.0s each) = 40.0s total -> Clip 11 (index 10) starts at 40.0s with 144 frames (6.0s).
        boxes = [
            {"id": f"b{i + 1}", "frames": 144 if i == 10 else 96, "exact": True, "seed": i + 1, "cut": True, "prompt": f"Shot {i + 1} of @image1."}
            for i in range(11)
        ]
        whisper_lyrics = {
            "version": 1,
            "source_name": "song_whisper.json",
            "source_sha256": "a" * 64,
            "enabled": True,
            "audio_slot": "audio1",
            "sync_audio": True,
            "mode": "lyrics",
            "granularity": "phrase",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 60.0,
            "direction": "passionate singing",
            "cues": [
                {"id": "cue1", "start": 43.0, "end": 45.2, "text": "Light up the skyline"},
            ],
            "words": [
                {"id": "word1", "start": 43.0, "end": 43.5, "text": "Light"},
                {"id": "word2", "start": 43.5, "end": 44.0, "text": "up"},
            ],
        }
        tl_data = {
            "version": 1,
            "workspace_mode": "music_video",
            "prompt": "",
            "boxes": boxes,
            "audio_clips": [
                {"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 60.0, "source_duration": 60.0}
            ],
            "timed_text": whisper_lyrics,
        }
        parsed = rules.parse(json.dumps(tl_data))
        dummy = {"image1": torch.zeros((1, 64, 64, 3))}
        # Clip 11 starts at 40.0s -> lyric at 43.0s–45.2s of the song MUST inject at clip-local 3s–5.2s (NOT 43s)!
        plan11 = rules.plan_box(parsed, 10, 39, True, 64, 64, "match", dummy, {})
        self.assertIn("at 3s-5.2s: <|lyrics_start|>Light up the skyline<|lyrics_end|>", plan11.prompt)
        self.assertNotIn("43s", plan11.prompt)
        self.assertTrue(dialogue.speaks(parsed, 10))
        self.assertFalse(dialogue.speaks(parsed, 0))

        # Trimming the synced audio clip by +2.0s (`source_start = 2.0`) shifts the 43.0s lyric to movie time 41.0s -> clip-local 1s-3.2s!
        tl_trimmed = json.loads(json.dumps(tl_data))
        tl_trimmed["audio_clips"][0]["source_start"] = 2.0
        parsed_trimmed = rules.parse(json.dumps(tl_trimmed))
        plan11_trimmed = rules.plan_box(parsed_trimmed, 10, 39, True, 64, 64, "match", dummy, {})
        self.assertIn("at 1s-3.2s: <|lyrics_start|>Light up the skyline<|lyrics_end|>", plan11_trimmed.prompt)

        # Word granularity injects individual word clip-local timestamps!
        tl_word = json.loads(json.dumps(tl_data))
        tl_word["timed_text"]["granularity"] = "word"
        parsed_word = rules.parse(json.dumps(tl_word))
        plan11_word = rules.plan_box(parsed_word, 10, 39, True, 64, 64, "match", dummy, {})
        self.assertIn("at 3s-3.5s: <|lyrics_start|>Light<|lyrics_end|>", plan11_word.prompt)
        self.assertIn("at 3.5s-4s: <|lyrics_start|>up<|lyrics_end|>", plan11_word.prompt)

        # Unlinking (`sync_audio: False`) ignores audio clip trimming and keeps independent clock (3s-5.2s).
        tl_unlinked = json.loads(json.dumps(tl_trimmed))
        tl_unlinked["timed_text"]["sync_audio"] = False
        parsed_unlinked = rules.parse(json.dumps(tl_unlinked))
        plan11_unlinked = rules.plan_box(parsed_unlinked, 10, 39, True, 64, 64, "match", dummy, {})
        self.assertIn("at 3s-5.2s: <|lyrics_start|>Light up the skyline<|lyrics_end|>", plan11_unlinked.prompt)

    def test_multi_performer_pose_merge_and_routes(self):
        # Two synthetic solo dancers merged into one composite color-coded @video1 video.
        dancer_a = torch.full((12, 96, 160, 3), 0.05)
        dancer_a[:, 15:85, 65:95, :] = 0.9
        dancer_b = torch.full((12, 96, 160, 3), 0.05)
        dancer_b[:, 15:85, 65:95, :] = 0.85

        merged_skel = h3mv_nodes.H3MV_MultiPerformerPoseMerge.execute(
            dancer_a, dancer_b, render_style="skeleton", backend="kinematic_fallback"
        )
        merged_man = h3mv_nodes.H3MV_MultiPerformerPoseMerge.execute(
            dancer_a, dancer_b, render_style="mannequin", backend="kinematic_fallback"
        )
        self.assertEqual(tuple(merged_skel.args[0].shape), (12, 96, 160, 3))
        self.assertEqual(tuple(merged_man.args[0].shape), (12, 96, 160, 3))
        self.assertIn("cyan skeleton = @image1", merged_skel.args[1])
        self.assertIn("magenta skeleton = @image2", merged_skel.args[1])
        self.assertIn("cyan mannequin = @image1", merged_man.args[1])
        self.assertIn("magenta mannequin = @image2", merged_man.args[1])

        # Verify all new V3 nodes registered in extension.
        ext = asyncio.run(h3mv_ext.comfy_entrypoint())
        node_ids = {cls.define_schema().node_id for cls in asyncio.run(ext.get_node_list())}
        self.assertTrue(
            {"H3MV_PrevizStage3D", "H3MV_MultiPerformerPoseMerge", "H3MV_FaceExpressionAuthor"}.issubset(node_ids)
        )

        # Verify new /h3mv/* HTTP routes work cleanly.
        lib_resp = asyncio.run(h3mv_routes.previz_library_handler(FakeRequest()))
        lib_data = json.loads(lib_resp.text)
        self.assertTrue(lib_data["ok"])
        self.assertEqual(len(lib_data["render_modes"]), 2)
        self.assertGreaterEqual(len(lib_data["dance_moves"]), 8)
        self.assertGreaterEqual(len(lib_data["face_presets"]), 5)

        bvh_resp = asyncio.run(h3mv_routes.previz_bvh_parse_handler(FakeRequest(body={"bvh_text": SAMPLE_MIXAMO_BVH})))
        bvh_data = json.loads(bvh_resp.text)
        self.assertTrue(bvh_data["ok"])
        self.assertEqual(bvh_data["frames"], 12)

        with mock.patch("folder_paths.get_output_directory", return_value=self.tmp):
            ren_resp = asyncio.run(
                h3mv_routes.previz_render_handler(
                    FakeRequest(body={"sequence": "route_test", "spec": {"render_mode": "mannequin", "frames": 8, "width": 160, "height": 96}})
                )
            )
            ren_data = json.loads(ren_resp.text)
            self.assertTrue(ren_data["ok"])
            self.assertTrue(os.path.isfile(ren_data["path"]))

            face_resp = asyncio.run(
                h3mv_routes.face_author_handler(
                    FakeRequest(body={"sequence": "route_test", "spec": {"preset": "confident_smirk", "frames": 8, "width": 160, "height": 96}})
                )
            )
            face_data = json.loads(face_resp.text)
            self.assertTrue(face_data["ok"])
            self.assertTrue(os.path.isfile(face_data["path"]))

    def test_reference_lanes_continuation_carry_edge_hold_no_ghost_invalidation_and_disabled_refs(self):
        with mock.patch("folder_paths.get_output_directory", return_value=self.tmp), \
             mock.patch("folder_paths.get_directory_by_type", side_effect=lambda t: self.tmp if t == "output" else self.tmp):
            pose_saved = h3mv_previz.render_and_save_previz(
                {
                    "render_mode": "mannequin",
                    "frames": 73,
                    "width": 160,
                    "height": 128,
                    "performers": [
                        {"id": "p1", "image_slot": "image1", "color": "cyan", "dance_move": "chorus_arms_wave"},
                        {"id": "p2", "image_slot": "image2", "color": "magenta", "dance_move": "hip_hop_bounce"},
                    ],
                },
                sequence_name="mv_cont_test",
                clip_name="cont_pose",
            )

            # Case 1: Disabled performer image2 is NOT injected into assemble_prompt.
            tl_disabled = {
                "version": 1,
                "prompt": "",
                "disabled_refs": ["image2"],
                "boxes": [{"id": "b1", "frames": 73, "seed": 1, "cut": True, "prompt": ""}],
                "reference_lanes": [{
                    "id": "rl_pose_1", "slot": "video1", "kind": "pose", "start": 0, "frames": 73,
                    "render_mode": "mannequin", "file": pose_saved["file"],
                    "performers": [{"slot": "image1", "color": "cyan"}, {"slot": "image2", "color": "magenta"}],
                }],
            }
            p_dis = rules.parse(json.dumps(tl_disabled))
            prompt_dis = rules.assemble_prompt(p_dis, 0)
            self.assertIn("@image1", prompt_dis)
            self.assertNotIn("@image2", prompt_dis)

            # Case 2: Box 1 has pose lane 0..73; continuing Box 2 (73..146, cut=False) has NO pose lane.
            # Editing Box 1's pose lane must NOT invalidate Box 2's layout_key or decode video1 into Box 2.
            tl_ghost = {
                "version": 1,
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 73, "seed": 1, "cut": True, "prompt": "Box 1 @image1"},
                    {"id": "b2", "frames": 73, "seed": 2, "cut": False, "prompt": "Box 2 @image1"},
                ],
                "reference_lanes": [{
                    "id": "rl_pose_b1", "slot": "video1", "kind": "pose", "start": 0, "frames": 73,
                    "render_mode": "mannequin", "file": pose_saved["file"],
                    "performers": [{"slot": "image1", "color": "cyan"}],
                }],
            }
            p_ghost_a = rules.parse(json.dumps(tl_ghost))
            k2_a = rules.layout_key(p_ghost_a, 1, 39)
            b2_imgs, _ = timeline_node.box_media(p_ghost_a, 1, 39, {"image1": torch.zeros((1, 128, 160, 3))}, {}, {}, {})
            self.assertNotIn("video1", b2_imgs)

            tl_ghost_b = json.loads(json.dumps(tl_ghost))
            tl_ghost_b["reference_lanes"][0]["render_mode"] = "skeleton"
            p_ghost_b = rules.parse(json.dumps(tl_ghost_b))
            k2_b = rules.layout_key(p_ghost_b, 1, 39)
            self.assertEqual(k2_a, k2_b)

            # Case 3: Continuing Box 2 (73..146, cut=False, carried=39) WITH pose lane starting at frame 73.
            # Carried prefix frames 0..38 of video1 MUST hold the first valid frame instead of pure black zeros!
            tl_edge = {
                "version": 1,
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 73, "seed": 1, "cut": True, "prompt": "Box 1 @image1"},
                    {"id": "b2", "frames": 73, "seed": 2, "cut": False, "prompt": ""},
                ],
                "reference_lanes": [{
                    "id": "rl_pose_b2", "slot": "video1", "kind": "pose", "start": 73, "frames": 73,
                    "render_mode": "mannequin", "file": pose_saved["file"],
                    "performers": [{"slot": "image1", "color": "cyan"}],
                }],
            }
            p_edge = rules.parse(json.dumps(tl_edge))
            edge_imgs, _ = timeline_node.box_media(p_edge, 1, 39, {"image1": torch.zeros((1, 128, 160, 3))}, {}, {}, {})
            self.assertIn("video1", edge_imgs)
            v1 = edge_imgs["video1"]
            self.assertEqual(v1.shape[0], rules.video_window(p_edge, 1, 39)[1])
            # Carried prefix frames 0..38 equal frame 39 (non-black mannequin frame), never zero-flashed.
            self.assertGreater(float(v1[0].max().item()), 0.5)
            self.assertTrue(torch.allclose(v1[0], v1[39]))

    def test_timed_text_vocals_on_screen_and_mixed_text_lanes_invalidate_layout_key(self):
        tl = {
            "version": 1,
            "prompt": "",
            "boxes": [{"id": "b1", "frames": 73, "seed": 1, "cut": True, "prompt": "Shot @image1", "vocals_on_screen": False}],
            "audio_clips": [{"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 10.0, "source_duration": 10.0}],
            "timed_text": {
                "version": 1, "source_name": "w.json", "source_sha256": "a" * 64,
                "enabled": True, "audio_slot": "audio1", "sync_audio": True,
                "mode": "lyrics", "granularity": "phrase", "only_when_vocals_on_screen": True,
                "start": 0.0, "source_start": 0.0, "duration": 10.0, "direction": "",
                "cues": [{"id": "c1", "start": 0.5, "end": 2.0, "text": "Neon lights"}],
            },
        }
        p_off = rules.parse(json.dumps(tl))
        tl_on = json.loads(json.dumps(tl))
        tl_on["boxes"][0]["vocals_on_screen"] = True
        p_on = rules.parse(json.dumps(tl_on))
        self.assertNotEqual(rules.layout_key(p_off, 0, 39), rules.layout_key(p_on, 0, 39))

        dummy = {"image1": torch.zeros((1, 64, 64, 3))}
        self.assertNotIn("Neon lights", rules.plan_box(p_off, 0, 39, True, 64, 64, "match", dummy, {}).prompt)
        self.assertIn("Neon lights", rules.plan_box(p_on, 0, 39, True, 64, 64, "match", dummy, {}).prompt)

    def test_bvh_mixamo_clavicle_vs_arm_inline_braces_and_jump_height(self):
        # Mixamo rig with LeftShoulder (clavicle) before LeftArm (shoulder), inline End Site braces, sibling RightArm,
        # multiple colon namespaces, and a big vertical jump on frame 1.
        rig_bvh = """HIERARCHY
ROOT char1:mixamorig:Hips {
  OFFSET 0.0 95.0 0.0
  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
  JOINT char1:mixamorig:Spine2 {
    OFFSET 0.0 38.0 0.0
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT char1:mixamorig:LeftShoulder {
      OFFSET 6.0 10.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      JOINT char1:mixamorig:LeftArm {
        OFFSET 14.0 0.0 0.0
        CHANNELS 3 Zrotation Xrotation Yrotation
        End Site { OFFSET 24.0 0.0 0.0 }
      }
    }
    JOINT char1:mixamorig:RightShoulder {
      OFFSET -6.0 10.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      JOINT char1:mixamorig:RightArm {
        OFFSET -14.0 0.0 0.0
        CHANNELS 3 Zrotation Xrotation Yrotation
        End Site { OFFSET -24.0 0.0 0.0 }
      }
    }
    JOINT char1:mixamorig:Head {
      OFFSET 0.0 32.0 0.0
      CHANNELS 3 Zrotation Xrotation Yrotation
      End Site { OFFSET 0.0 16.0 0.0 }
    }
  }
  JOINT char1:mixamorig:LeftFoot {
    OFFSET 11.0 -95.0 0.0
    CHANNELS 3 Zrotation Xrotation Yrotation
    End Site { OFFSET 0.0 -5.0 10.0 }
  }
}
MOTION
Frames: 5
Frame Time: 0.0416667
0 95 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
0 95 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
0 200 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
0 95 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
0 95 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
"""
        parsed = h3mv_bvh.parse_bvh(rig_bvh)
        # RightShoulder must be a child of Spine2 (index 1), NOT LeftArm!
        r_sh = next(n for n in parsed["nodes"] if n["name"].endswith("RightShoulder"))
        spine2_idx = next(i for i, n in enumerate(parsed["nodes"]) if n["name"].endswith("Spine2"))
        self.assertEqual(r_sh["parent"], spine2_idx)

        jf = h3mv_bvh.bvh_to_joint_frames(rig_bvh, target_fps=24.0)
        pts0 = jf["joint_frames"][0]
        # LeftArm is at x=+20 (6+14), whereas LeftShoulder clavicle is at x=+6 -> LeftArm must win!
        l_sh_x = float(pts0[h3mv_bvh.JOINT_INDEX["l_shoulder"], 0])
        r_sh_x = float(pts0[h3mv_bvh.JOINT_INDEX["r_shoulder"], 0])
        self.assertGreater(l_sh_x, 0.14)
        self.assertLess(r_sh_x, -0.14)
        # Frame 0 standing height (head - foot) stays ~1.5-1.75m despite the +105 unit jump on frame 2!
        span0 = float(pts0[h3mv_bvh.JOINT_INDEX["head"], 1] - pts0[h3mv_bvh.JOINT_INDEX["l_ankle"], 1])
        self.assertGreater(span0, 1.35)

    def test_face_expression_author_node_respects_preset_defaults(self):
        closed_out = h3mv_nodes.H3MV_FaceExpressionAuthor.execute(
            preset="neutral_closed", use_preset_defaults=True, frames=12, width=160, height=128
        )
        open_out = h3mv_nodes.H3MV_FaceExpressionAuthor.execute(
            preset="neutral_closed", use_preset_defaults=False, frames=12, width=160, height=128, jaw_open=0.85
        )
        # neutral_closed with use_preset_defaults=True keeps mouth closed; overriding jaw_open=0.85 opens it clearly.
        self.assertNotIn("open-mouth", closed_out.args[1].lower())
        self.assertIn("open-mouth", open_out.args[1].lower())
        self.assertGreater((closed_out.args[0][0] - open_out.args[0][0]).abs().sum().item(), 1.0)


if __name__ == "__main__":
    unittest.main()
