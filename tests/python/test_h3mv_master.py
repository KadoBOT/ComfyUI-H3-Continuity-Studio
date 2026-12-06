import asyncio
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
import wave
from unittest import mock

import av
import numpy as np
import torch

from h3_continuity import timeline as rules

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACK_DIR = os.path.join(ROOT, "packages", "ComfyUI-H3-MusicVideo")
if PACK_DIR not in sys.path:
    sys.path.insert(0, PACK_DIR)

from h3_music_video import extension as h3mv_ext  # noqa: E402
from h3_music_video import face as h3mv_face  # noqa: E402
from h3_music_video import master as h3mv_master  # noqa: E402
from h3_music_video import nodes as h3mv_nodes  # noqa: E402
from h3_music_video import pose as h3mv_pose  # noqa: E402
from h3_music_video import routes as h3mv_routes  # noqa: E402


class FakeRequest:
    def __init__(self, *, body=None):
        self._body = body

    async def json(self):
        return self._body


def _make_portrait_clip(frames: int, h: int = 96, w: int = 160, mouth_open: float = 0.05) -> torch.Tensor:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w * 0.5, h * 0.5
    face_mask = (((xx - cx) / (w * 0.22)) ** 2 + ((yy - cy) / (h * 0.35)) ** 2) <= 1.0
    out = np.full((frames, h, w, 3), 0.12, dtype=np.float32)
    for t in range(frames):
        out[t][face_mask] = np.array([0.80, 0.66, 0.56], dtype=np.float32)
        m_ry = max(1.0, h * 0.70 * (0.015 + 0.08 * mouth_open))
        m_in = (((xx - cx) / (w * 0.08)) ** 2 + ((yy - (h * 0.67)) / m_ry) ** 2) <= 1.0
        out[t][m_in & face_mask] = np.array([0.08, 0.04, 0.04], dtype=np.float32)
    return torch.from_numpy(out).float()


def _make_master_audio(duration_s: float, sample_rate: int = 48000) -> dict:
    n = int(round(duration_s * sample_rate))
    t = torch.arange(n, dtype=torch.float32) / float(sample_rate)
    left = 0.30 * torch.sin(2.0 * math.pi * 220.0 * t)
    right = 0.25 * torch.sin(2.0 * math.pi * 330.0 * t)
    return {"waveform": torch.stack([left, right], dim=0).unsqueeze(0), "sample_rate": sample_rate}


class H3MusicVideoMasterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3mv-master-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_beat_multi_angle_cutter_generates_valid_video_layers_1_switches(self):
        for angles, fade, pattern in [
            (["b001", "b001b"], 0, "round_robin"),
            (["b001", "b001b", "b001c"], 4, "ping_pong"),
            (["b001", "b001b", "b001c", "b001d"], 6, "hero_accent"),
        ]:
            node_out = h3mv_nodes.H3MV_BeatMultiAngleCutter.execute(
                video_ids_csv=",".join(angles),
                played_frames=144,
                bpm=120.0,
                beats_per_cut=2.0,
                fade_frames=fade,
                pattern=pattern,
            )
            sw = json.loads(node_out.args[0])
            self.assertEqual(sw["fade"], fade)
            self.assertGreaterEqual(len(sw["cuts"]), len(angles) - 1)

            # Validate directly against core H3C_Timeline + h3_continuity.layers.validate()!
            tl_json = json.dumps(
                {
                    "version": 1,
                    "workspace_mode": "music_video",
                    "requires": ["video-layers-1"],
                    "boxes": [
                        {
                            "id": angles[0],
                            "frames": 141,  # 17*8 + 5 = 141f played
                            "cut": True,
                            "prompt": "Main angle performance.",
                            "layers": [
                                {"id": lid, "seed": 100 + idx, "prompt": f"Angle {idx + 2}."}
                                for idx, lid in enumerate(angles[1:])
                            ],
                            "switch": h3mv_master.build_beat_synced_switch(
                                angles, 141, bpm=120.0, beats_per_cut=2.0, fade_frames=fade, pattern=pattern
                            ),
                        }
                    ],
                }
            )
            parsed = rules.parse(tl_json)
            self.assertIn(angles[0], parsed.switches)
            self.assertEqual(len(parsed.layers[angles[0]]), len(angles) - 1)

    def test_long_song_sample_clock_alignment_prevents_drift(self):
        # Roadmap risk case: 4915 frames @ 24 fps = 204.791667 s vs 204.800 s naive audio length.
        target_samples = h3mv_master.exact_master_audio_samples(4915, 48000, fps=24.0)
        self.assertEqual(target_samples, 9830000)
        drift_ms = abs((4915 / 24.0) - (target_samples / 48000.0)) * 1000.0
        self.assertLess(drift_ms, 0.05)

    def test_full_song_end_to_end_smoke_build_av_sync_under_one_frame(self):
        # 1) Native H3 establishing shot (24f @ 24fps, 160x96)
        clip_establish = _make_portrait_clip(24, 96, 160, mouth_open=0.02)

        # 2) Imported 16 fps dance clip normalized to 24 fps CFR + ingested via imported-videos-1
        dance_16fps = _make_portrait_clip(16, 100, 150, mouth_open=0.05)
        seq_folder = os.path.join(self.tmp, "h3_sequences", "full_mv_smoke")
        ingested = h3mv_pose.ingest_pose_rendered_clip(
            seq_folder,
            dance_16fps,
            box_id="b_dance",
            clip_name="chorus_dance",
            src_fps=16.0,
            has_native_scene_root=True,
        )
        self.assertEqual(ingested["advisory"], "")
        clip_dance_24, _ = h3mv_pose.normalize_fps_to_24(dance_16fps, src_fps=16.0, align_32px=True)

        # 3) Face-driven vocal close-up clip (16 fps driving actor -> 24 fps composited)
        driving_16fps = _make_portrait_clip(16, 96, 160, mouth_open=0.75)
        vocal_base = _make_portrait_clip(24, 96, 160, mouth_open=0.02)
        face_res = h3mv_face.run_face_performance_pass(
            vocal_base,
            driving_16fps,
            driving_fps=16.0,
            backend="warper_fallback",
            vocals_on_screen=True,
        )
        clip_vocal = face_res["composited_images"]

        # 4) Rear / closed-lip outro clip untouched by face pass
        rear_base = _make_portrait_clip(24, 96, 160, mouth_open=0.01)
        rear_res = h3mv_face.run_face_performance_pass(
            rear_base,
            driving_16fps,
            driving_fps=16.0,
            backend="warper_fallback",
            vocals_on_screen=False,
        )
        self.assertTrue(torch.equal(rear_res["composited_images"], rear_base))

        # 5) Stitch all 4 clips (96 frames = 4.000 s @ 24 fps) + Master 48 kHz audio slightly mismatched (4.15 s)
        stitched = torch.cat([clip_establish, clip_dance_24, clip_vocal, rear_res["composited_images"]], dim=0)
        self.assertEqual(tuple(stitched.shape), (96, 96, 160, 3))
        master_audio = _make_master_audio(4.15, sample_rate=48000)

        with mock.patch("folder_paths.get_output_directory", return_value=self.tmp):
            exp_out = h3mv_nodes.H3MV_MasterExport.execute(
                stitched,
                master_audio,
                export_name="full_mv_smoke_master",
                sequence_name="full_mv_smoke",
                crf=16,
                lut_strength=0.15,
            )

        mp4_path, wav_path = exp_out.args[0], exp_out.args[1]
        report = json.loads(exp_out.args[2])
        self.assertTrue(os.path.isfile(mp4_path))
        self.assertTrue(os.path.isfile(wav_path))
        self.assertTrue(report["within_one_frame"])
        self.assertLess(report["av_sync_drift_ms"], 41.0, f"A/V drift must be < 1 frame (41ms), got {report['av_sync_drift_ms']}ms")

        # Verify 24-bit PCM Master WAV exact sample count & format.
        with wave.open(wav_path, "rb") as wf:
            self.assertEqual(wf.getnchannels(), 2)
            self.assertEqual(wf.getsampwidth(), 3)  # 24-bit PCM
            self.assertEqual(wf.getframerate(), 48000)
            self.assertEqual(wf.getnframes(), 96 * 48000 // 24)

        # Verify MP4 has both video and audio streams cleanly decodable via PyAV.
        with av.open(mp4_path) as container:
            self.assertEqual(len(container.streams.video), 1)
            self.assertEqual(len(container.streams.audio), 1)
            decoded_frames = sum(1 for _ in container.decode(video=0))
            self.assertEqual(decoded_frames, 96)

    def test_master_route_and_all_nodes_registered(self):
        ext = asyncio.run(h3mv_ext.comfy_entrypoint())
        node_ids = {cls.define_schema().node_id for cls in asyncio.run(ext.get_node_list())}
        self.assertEqual(len(node_ids), 16)
        self.assertTrue({
            "H3MV_BeatMultiAngleCutter",
            "H3MV_MasterExport",
            "H3MV_PrevizStage3D",
            "H3MV_MultiPerformerPoseMerge",
            "H3MV_FaceExpressionAuthor",
        }.issubset(node_ids))

        resp = asyncio.run(
            h3mv_routes.master_cut_plan_handler(
                FakeRequest(
                    body={
                        "video_ids": ["b001", "b001b", "b001c"],
                        "played_frames": 144,
                        "bpm": 128.0,
                        "beats_per_cut": 2.0,
                        "fade_frames": 3,
                        "pattern": "round_robin",
                    }
                )
            )
        )
        payload = json.loads(resp.text)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["switch"]["fade"], 3)
        self.assertGreaterEqual(len(payload["switch"]["cuts"]), 2)


if __name__ == "__main__":
    unittest.main()
