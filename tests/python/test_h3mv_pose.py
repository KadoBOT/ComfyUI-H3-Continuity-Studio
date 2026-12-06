import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import imported_videos, protection, timeline as rules, timing

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACK_DIR = os.path.join(ROOT, "packages", "ComfyUI-H3-MusicVideo")
if PACK_DIR not in sys.path:
    sys.path.insert(0, PACK_DIR)

from h3_music_video import extension as h3mv_ext  # noqa: E402
from h3_music_video import nodes as h3mv_nodes  # noqa: E402
from h3_music_video import pose as h3mv_pose  # noqa: E402
from h3_music_video import routes as h3mv_routes  # noqa: E402


class FakeVideoVAE:
    """Lightweight CPU Video VAE returning H3 `(1, 24, tokens, H/16, W/16)` latents."""

    def __init__(self):
        self.encode_calls = []

    def encode(self, frames: torch.Tensor) -> torch.Tensor:
        t, h, w = int(frames.shape[0]), int(frames.shape[1]), int(frames.shape[2])
        self.encode_calls.append((t, h, w))
        toks = timing.tokens_for_frames(t)
        return torch.full((1, 24, toks, h // 16, w // 16), 0.25, dtype=torch.float32)


class FakeRequest:
    def __init__(self, *, query=None, body=None):
        self.query = query or {}
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _make_dancer_batch(frames: int, height: int, width: int) -> torch.Tensor:
    """Synthetic `[T, H, W, 3]` clip of a bright moving silhouette on a dark background."""
    batch = torch.full((frames, height, width, 3), 0.05, dtype=torch.float32)
    for t in range(frames):
        cx = int(width * (0.35 + 0.30 * (t / max(1, frames - 1))))
        x0 = max(2, cx - width // 10)
        x1 = min(width - 2, cx + width // 10)
        y0 = max(2, int(height * 0.12))
        y1 = min(height - 2, int(height * 0.90))
        batch[t, y0:y1, x0:x1, 0] = 0.85
        batch[t, y0:y1, x0:x1, 1] = 0.55 + 0.3 * (t / max(1, frames - 1))
        batch[t, y0:y1, x0:x1, 2] = 0.25
    return batch


class H3MusicVideoPoseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3mv-pose-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fps_normalize_24_converts_16fps_smooth_blend_and_aligns_32px(self):
        raw = _make_dancer_batch(49, 100, 150)

        out_blend, info_blend = h3mv_pose.normalize_fps_to_24(raw, src_fps=16.0, mode="blend", align_32px=True)
        out_nearest, info_nearest = h3mv_pose.normalize_fps_to_24(raw, src_fps=16.0, mode="nearest", align_32px=True)

        # 49 frames @ 16 fps -> round(49 * 24 / 16) = 74 frames @ 24 fps; 150x100 -> 160x96 (32px-aligned)
        self.assertEqual(tuple(out_blend.shape), (74, 96, 160, 3))
        self.assertEqual(tuple(out_nearest.shape), (74, 96, 160, 3))
        self.assertTrue(info_blend["aligned_32px"])
        self.assertEqual(info_blend["width"], 160)
        self.assertEqual(info_blend["height"], 96)
        self.assertEqual(info_blend["target_fps"], 24.0)
        self.assertEqual(info_nearest["mode"], "nearest")

        # Blend mode must smoothly interpolate mid-frames rather than duplicating nearest frames.
        diff = (out_blend - out_nearest).abs().max().item()
        self.assertGreater(diff, 1e-3, "blend VFI must differ from nearest frame duplication")

        # ComfyUI node wrapper returns matching tensor + JSON metadata.
        node_out = h3mv_nodes.H3MV_FPSNormalize24.execute(raw, src_fps=16.0, mode="blend", align_32px=True)
        self.assertEqual(tuple(node_out.args[0].shape), (74, 96, 160, 3))
        meta = json.loads(node_out.args[1])
        self.assertEqual(meta["output_frames"], 74)

    def test_dwpose_extractor_fallback_17f_keyframes_and_disk_cache(self):
        raw = _make_dancer_batch(49, 96, 160)
        cache_dir = os.path.join(self.tmp, "mv_cache", "pose")

        first = h3mv_pose.extract_pose_sequence(
            raw,
            src_fps=16.0,
            normalize_to_24fps=True,
            keyframe_step=17,
            backend="kinematic_fallback",
            cache_dir=cache_dir,
        )
        self.assertEqual(tuple(first["pose_images"].shape), (74, 96, 160, 3))
        self.assertEqual(first["keyframe_indices"], [0, 17, 34, 51, 68, 73])
        self.assertEqual(tuple(first["keyframe_poses"].shape), (6, 96, 160, 3))
        self.assertFalse(first["metadata"]["cached"])
        self.assertEqual(first["metadata"]["backend"], "kinematic_fallback")
        # Skeleton strokes must be visibly drawn (not all-black).
        self.assertGreater(first["pose_images"].max().item(), 0.9)

        # Second invocation with identical frames must hit mv_cache/pose disk cache.
        second = h3mv_pose.extract_pose_sequence(
            raw,
            src_fps=16.0,
            normalize_to_24fps=True,
            keyframe_step=17,
            backend="kinematic_fallback",
            cache_dir=cache_dir,
        )
        self.assertTrue(second["metadata"]["cached"])
        self.assertTrue(torch.allclose(first["pose_images"], second["pose_images"]))

    def test_pose_guide_export_writes_valid_h3_previews(self):
        raw = _make_dancer_batch(39, 96, 160)
        res = h3mv_pose.extract_pose_sequence(
            raw,
            src_fps=24.0,
            normalize_to_24fps=False,
            keyframe_step=17,
            backend="kinematic_fallback",
        )
        preview_dir = os.path.join(self.tmp, "h3_previews")
        manifest = h3mv_pose.export_pose_guides(
            res["keyframe_poses"],
            res["keyframe_indices"],
            box_id="b001",
            output_dir=preview_dir,
        )
        self.assertEqual(manifest["count"], len(res["keyframe_indices"]))
        self.assertEqual([g["frame"] for g in manifest["guides"]], [0, 17, 34, 38])
        for item in manifest["guides"]:
            guide = item["guide"]
            self.assertEqual(guide["subfolder"], "h3_previews")
            full_path = os.path.join(preview_dir, guide["filename"])
            self.assertTrue(os.path.isfile(full_path))
            # Verify compatibility with core H3C_Timeline preview_file sanitizer.
            resolved = rules.preview_file(guide)
            self.assertEqual(resolved, "h3_previews/" + guide["filename"])

    def test_pose_clip_ingest_16fps_dance_integrates_with_imported_videos_and_tail_carry(self):
        # 49 frames @ 16 fps -> 74 frames @ 24 fps CFR, 160x96 (32px-aligned, fast-copy friendly).
        dance_16fps = _make_dancer_batch(49, 100, 150)
        seq_folder = os.path.join(self.tmp, "h3_sequences", "mv_dance_test")

        ingested = h3mv_pose.ingest_pose_rendered_clip(
            seq_folder,
            dance_16fps,
            box_id="b_dance",
            clip_name="chorus_dance",
            src_fps=16.0,
            vfi_mode="blend",
            has_native_scene_root=False,
        )
        self.assertIn("H3C_ContinuityProtection", ingested["advisory"])
        self.assertEqual(ingested["normalization"]["output_frames"], 74)
        self.assertEqual(ingested["normalization"]["width"], 160)
        self.assertEqual(ingested["normalization"]["height"], 96)

        entry = ingested["entry"]
        box = ingested["timeline_box"]
        self.assertEqual(box["frames"], 74)
        self.assertTrue(box["imported"])
        self.assertTrue(box["exact"])

        # Timeline with native H3 establishing shot + imported dance clip + H3 tail_carry continuation.
        tl = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "workspace_mode": "music_video",
                    "requires": ["imported-videos-1"],
                    "boxes": [
                        {"id": "b_root", "frames": 73, "cut": True, "prompt": "Native H3 establishing shot."},
                        box,
                        {"id": "b_cont", "frames": 68, "cut": False, "prompt": "H3 continuation from dance tail."},
                    ],
                }
            )
        )
        self.assertEqual(len(tl.boxes), 3)

        # Lazy 39-frame tail latent encoding via imported_videos.encode_clip_window for H3 tail_carry.
        vae = FakeVideoVAE()
        v_lat, a_lat, grid_frames = imported_videos.encode_clip_window(
            seq_folder,
            entry,
            start_frame=entry["frames"] - 39,
            frame_count=39,
            width=160,
            height=96,
            vae=vae,
            carry_audio=False,
        )
        self.assertEqual(grid_frames, 39)
        self.assertEqual(tuple(v_lat.shape), (1, 24, timing.tokens_for_frames(39), 6, 10))
        self.assertEqual(a_lat.shape[1], 32)
        self.assertEqual(vae.encode_calls, [(39, 96, 160)])

        # Native root at index 0 keeps H3C_ContinuityProtection active (status='ready') for scene children!
        native_root_entry = {
            "index": 1,
            "file": "seg001.mp4",
            "latent": "seg001.safetensors",
            "frames": 73,
            "played": 73,
            "timeline": {"box": "b_root"},
        }
        # Save dummy latent file so protection.source_info sees a real native root latent.
        with open(os.path.join(seq_folder, "seg001.safetensors"), "wb") as handle:
            handle.write(b"dummy")
        prot = protection.source_info(
            tl,
            2,
            {1: native_root_entry, 2: entry},
            lambda idx, e: True,
            [],
            0,
        )
        self.assertEqual(prot["status"], "ready")

        # Verify no advisory when has_native_scene_root=True.
        with mock.patch("folder_paths.get_output_directory", return_value=self.tmp):
            node_out = h3mv_nodes.H3MV_PoseClipIngest.execute(
                dance_16fps,
                sequence_name="mv_dance_test",
                box_id="b_dance_2",
                src_fps=16.0,
                has_native_scene_root=True,
            )
            info = json.loads(node_out.args[1])
            self.assertEqual(info["advisory"], "")

    def test_pose_routes_and_node_registration(self):
        ext = asyncio.run(h3mv_ext.comfy_entrypoint())
        node_ids = {cls.define_schema().node_id for cls in asyncio.run(ext.get_node_list())}
        self.assertTrue(
            {"H3MV_FPSNormalize24", "H3MV_DWPoseExtractor", "H3MV_PoseGuideExport", "H3MV_PoseClipIngest"}.issubset(
                node_ids
            )
        )

        # /h3mv/pose/preview handler computes 16->24fps frame count, 17f keyframes, and root advisory.
        req = FakeRequest(
            body={
                "src_fps": 16.0,
                "frames": 49,
                "keyframe_step": 17,
                "mode": "imported_video",
                "has_native_scene_root": False,
            }
        )
        resp = asyncio.run(h3mv_routes.pose_preview_handler(req))
        payload = json.loads(resp.text)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["frames_24fps"], 74)
        self.assertEqual(payload["keyframe_indices"], [0, 17, 34, 51, 68, 73])
        self.assertEqual(len(payload["warnings"]), 2)

        # /h3mv/pose/list handler returns cached pose files under mv_cache/pose.
        cache_dir = os.path.join(self.tmp, "h3_sequences", "demo_seq", "mv_cache", "pose")
        os.makedirs(cache_dir, exist_ok=True)
        with open(os.path.join(cache_dir, "pose_abc123.pt"), "wb") as handle:
            handle.write(b"1234")
        with mock.patch("folder_paths.get_output_directory", return_value=self.tmp):
            list_resp = asyncio.run(h3mv_routes.pose_list_handler(FakeRequest(query={"sequence": "demo_seq"})))
        list_payload = json.loads(list_resp.text)
        self.assertTrue(list_payload["ok"])
        self.assertEqual(len(list_payload["items"]), 1)
        self.assertEqual(list_payload["items"][0]["file"], "pose_abc123.pt")


if __name__ == "__main__":
    unittest.main()
