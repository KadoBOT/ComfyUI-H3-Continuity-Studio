import asyncio
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACK_DIR = os.path.join(ROOT, "packages", "ComfyUI-H3-MusicVideo")
if PACK_DIR not in sys.path:
    sys.path.insert(0, PACK_DIR)

from h3_music_video import extension as h3mv_ext  # noqa: E402
from h3_music_video import face as h3mv_face  # noqa: E402
from h3_music_video import nodes as h3mv_nodes  # noqa: E402
from h3_music_video import routes as h3mv_routes  # noqa: E402


class FakeRequest:
    def __init__(self, *, query=None, body=None):
        self.query = query or {}
        self._body = body

    async def json(self):
        return self._body


def _make_portrait_batch(frames: int, height: int = 128, width: int = 128, *, mouth_curve=None, brow_curve=None) -> torch.Tensor:
    """Synthetic stylized 2.5D portrait `[T, H, W, 3]` with controllable mouth opening & brow height."""
    out = np.zeros((frames, height, width, 3), dtype=np.float32)
    # Textured painterly background (distinct cyan/navy gradient so we can assert zero background bleed).
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    bg_r = 0.08 + 0.05 * (xx / width)
    bg_g = 0.12 + 0.08 * (yy / height)
    bg_b = 0.22 + 0.10 * (xx / width)

    cx, cy = width * 0.5, height * 0.5
    fx0, fx1 = int(width * 0.25), int(width * 0.75)
    fy0, fy1 = int(height * 0.15), int(height * 0.85)
    bw, bh = float(fx1 - fx0), float(fy1 - fy0)

    face_mask = (((xx - cx) / (bw * 0.5)) ** 2 + ((yy - cy) / (bh * 0.5)) ** 2) <= 1.0
    for t in range(frames):
        frame = np.stack([bg_r, bg_g, bg_b], axis=-1)
        # Warm skin/2.5D face tone
        frame[face_mask] = np.array([0.82, 0.68, 0.58], dtype=np.float32)

        m_open = float(mouth_curve[t]) if mouth_curve is not None else 0.05
        b_lift = float(brow_curve[t]) if brow_curve is not None else 0.45

        # Draw dark mouth opening proportional to m_open
        mouth_cy = fy0 + bh * 0.74
        mouth_rx = bw * 0.18
        mouth_ry = max(1.0, bh * (0.015 + 0.095 * m_open))
        m_inside = (((xx - cx) / mouth_rx) ** 2 + ((yy - mouth_cy) / mouth_ry) ** 2) <= 1.0
        frame[m_inside & face_mask] = np.array([0.08, 0.04, 0.04], dtype=np.float32)

        # Draw brow ridge shifted vertically by b_lift
        brow_y = fy0 + bh * (0.31 - 0.14 * b_lift)
        brow_inside = (((xx - cx) / (bw * 0.28)) ** 2 + ((yy - brow_y) / (bh * 0.032)) ** 2) <= 1.0
        frame[brow_inside & face_mask] = np.array([0.14, 0.10, 0.09], dtype=np.float32)

        out[t] = frame
    return torch.from_numpy(out).float()


def _make_vocal_audio(frames_24fps: int, active_slice: tuple[int, int], sr: int = 24000) -> dict:
    total_samples = int(round(frames_24fps * sr / 24.0))
    wave = torch.zeros((1, 2, total_samples), dtype=torch.float32)
    s0 = int(round(active_slice[0] * sr / 24.0))
    s1 = min(total_samples, int(round(active_slice[1] * sr / 24.0)))
    t = torch.arange(max(0, s1 - s0), dtype=torch.float32) / float(sr)
    tone = 0.45 * torch.sin(2.0 * math.pi * 320.0 * t)
    wave[0, 0, s0:s1] = tone
    wave[0, 1, s0:s1] = tone
    return {"waveform": wave, "sample_rate": sr}


class H3MusicVideoFaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3mv-face-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_face_landmark_overlay_colors_and_disk_cache(self):
        frames = _make_portrait_batch(12, mouth_curve=np.linspace(0.1, 0.9, 12))
        cache_dir = os.path.join(self.tmp, "mv_cache", "face")

        first = h3mv_face.extract_face_landmarks(frames, backend="analytic_fallback", cache_dir=cache_dir)
        self.assertEqual(tuple(first["overlay_images"].shape), (12, 128, 128, 3))
        self.assertFalse(first["metadata"]["cached"])
        # Mouth opening metric should trend upward across frames.
        self.assertGreater(first["frames"][-1]["mouth_open"], first["frames"][0]["mouth_open"])
        # Color-coded landmarks modify overlay pixels visibly vs raw input.
        self.assertGreater((first["overlay_images"] - frames).abs().max().item(), 0.2)

        # Second call hits disk cache cleanly.
        second = h3mv_face.extract_face_landmarks(frames, backend="analytic_fallback", cache_dir=cache_dir)
        self.assertTrue(second["metadata"]["cached"])
        self.assertTrue(torch.allclose(first["overlay_images"], second["overlay_images"]))

    def test_face_performance_pass_16fps_driving_high_correlation_and_untouched_bg_and_non_vocal(self):
        # 16 fps driving actor video (like media_1796530753194_b6989e3c.mp4) driving a 24 fps H3 clip.
        drv_mouth = [0.05 + 0.85 * (0.5 - 0.5 * math.cos(2.0 * math.pi * i / 15.0)) for i in range(16)]
        drv_brow = [0.20 + 0.65 * (i / 15.0) for i in range(16)]
        driving_16fps = _make_portrait_batch(16, mouth_curve=drv_mouth, brow_curve=drv_brow)

        # Target 24 fps H3 portrait (initially neutral closed lips, stylized background).
        target_24fps = _make_portrait_batch(24, mouth_curve=[0.02] * 24, brow_curve=[0.25] * 24)

        perf_out = h3mv_nodes.H3MV_FacePerformancePass.execute(
            target_24fps,
            driving_16fps,
            driving_fps=16.0,
            backend="warper_fallback",
            vocals_on_screen=True,
            only_when_vocals_on_screen=True,
            expression_scale=1.0,
            feather_px=12,
        )
        composited = perf_out.args[0]
        face_mask = perf_out.args[1]
        meta = json.loads(perf_out.args[2])

        self.assertEqual(meta["status"], "applied")
        self.assertTrue(meta["driving_fps_normalized"])
        self.assertEqual(tuple(composited.shape), (24, 128, 128, 3))
        self.assertEqual(tuple(face_mask.shape), (24, 128, 128))

        # Background corners outside the feathered face ellipse MUST stay byte-for-byte untouched (no bbox seam).
        self.assertTrue(torch.allclose(composited[:, :10, :10, :], target_24fps[:, :10, :10, :]))
        self.assertTrue(torch.allclose(composited[:, -10:, -10:, :], target_24fps[:, -10:, -10:, :]))

        # Side-by-side QC verifies strong mouth-open & brow-height correlation between driving and composited output!
        qc_out = h3mv_nodes.H3MV_FaceLandmarkOverlay.execute(
            composited,
            driving_images=driving_16fps,
            driving_fps=16.0,
            backend="analytic_fallback",
        )
        side_by_side = qc_out.args[1]
        align = json.loads(qc_out.args[2])
        self.assertEqual(tuple(side_by_side.shape), (24, 128, 256, 3))
        self.assertGreater(align["mouth_open_correlation"], 0.85)
        self.assertGreater(align["brow_height_correlation"], 0.80)

        # Non-vocal / rear shot (`vocals_on_screen=False`) MUST remain completely untouched!
        skipped = h3mv_nodes.H3MV_FacePerformancePass.execute(
            target_24fps,
            driving_16fps,
            driving_fps=16.0,
            backend="warper_fallback",
            vocals_on_screen=False,
            only_when_vocals_on_screen=True,
        )
        self.assertTrue(torch.equal(skipped.args[0], target_24fps))
        self.assertEqual(json.loads(skipped.args[2])["status"], "skipped_non_vocal")

    def test_vocal_lipsync_pass_drives_voiced_frames_and_skips_non_vocal(self):
        target = _make_portrait_batch(24, mouth_curve=[0.02] * 24)
        # Vocals active strictly on frames [8, 16), silent on [0, 8) and [16, 24).
        vocal_stem = _make_vocal_audio(24, active_slice=(8, 16))

        ls_out = h3mv_nodes.H3MV_VocalLipSyncPass.execute(
            target,
            vocal_stem,
            vocals_on_screen=True,
            only_when_vocals_on_screen=True,
            backend="audio_envelope_fallback",
        )
        synced = ls_out.args[0]
        info = json.loads(ls_out.args[1])

        self.assertEqual(info["status"], "applied")
        self.assertGreaterEqual(info["active_vocal_frames"], 7)
        # Silent prefix & suffix frames remain untouched; active vocal frames articulate the mouth.
        self.assertTrue(torch.equal(synced[:6], target[:6]))
        self.assertGreater((synced[10:14] - target[10:14]).abs().max().item(), 0.25)

        # Rear / instrumental clip (`vocals_on_screen=False`) remains completely untouched.
        rear_out = h3mv_nodes.H3MV_VocalLipSyncPass.execute(
            target,
            vocal_stem,
            vocals_on_screen=False,
            only_when_vocals_on_screen=True,
            backend="audio_envelope_fallback",
        )
        self.assertTrue(torch.equal(rear_out.args[0], target))
        self.assertEqual(json.loads(rear_out.args[1])["status"], "skipped_non_vocal")

    def test_face_routes_and_node_registration(self):
        ext = asyncio.run(h3mv_ext.comfy_entrypoint())
        node_ids = {cls.define_schema().node_id for cls in asyncio.run(ext.get_node_list())}
        self.assertTrue(
            {"H3MV_FaceLandmarkOverlay", "H3MV_FacePerformancePass", "H3MV_VocalLipSyncPass"}.issubset(node_ids)
        )

        # /h3mv/face/plan recommends wan_animate_crop for stylized 2.5D driving video and skip for rear shots.
        resp_25d = asyncio.run(
            h3mv_routes.face_plan_handler(
                FakeRequest(body={"vocals_on_screen": True, "has_driving_video": True, "driving_fps": 16.0, "stylized_25d": True})
            )
        )
        p25 = json.loads(resp_25d.text)
        self.assertEqual(p25["action"], "video_driven")
        self.assertEqual(p25["recommended_backend"], "wan_animate_crop")
        self.assertEqual(len(p25["warnings"]), 2)

        resp_rear = asyncio.run(h3mv_routes.face_plan_handler(FakeRequest(body={"vocals_on_screen": False})))
        self.assertEqual(json.loads(resp_rear.text)["action"], "skip_non_vocal")

        # /h3mv/face/list reports cached face landmark bundles.
        cache_dir = os.path.join(self.tmp, "h3_sequences", "mv_face_seq", "mv_cache", "face")
        os.makedirs(cache_dir, exist_ok=True)
        with open(os.path.join(cache_dir, "face_lm_deadbeef.pt"), "wb") as handle:
            handle.write(b"123456")
        with mock.patch("folder_paths.get_output_directory", return_value=self.tmp):
            list_resp = asyncio.run(h3mv_routes.face_list_handler(FakeRequest(query={"sequence": "mv_face_seq"})))
        list_payload = json.loads(list_resp.text)
        self.assertTrue(list_payload["ok"])
        self.assertEqual(len(list_payload["items"]), 1)
        self.assertEqual(list_payload["items"][0]["file"], "face_lm_deadbeef.pt")


if __name__ == "__main__":
    unittest.main()
