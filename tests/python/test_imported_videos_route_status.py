import asyncio
import json
import math
import os
import shutil
import tempfile
import unittest
from unittest import mock

import av
import numpy as np
import torch

from h3_continuity import imported_videos, media, nodes as continuity, routes, store, timeline as rules, timeline_node


def _make_sine_waveform(frames_24fps: int, sample_rate: int = 48000, channels: int = 2, freq: float = 440.0) -> torch.Tensor:
    total = round(frames_24fps * sample_rate / 24)
    t = torch.arange(total, dtype=torch.float32) / float(sample_rate)
    tone = 0.25 * torch.sin(2.0 * math.pi * freq * t)
    if channels == 1:
        return tone.unsqueeze(0)
    return torch.stack([tone, -tone], dim=0)


def _write_clean_mp4(path: str, width: int, height: int, frames: int, fps: int = 24, *, with_audio: bool = False):
    waveform = _make_sine_waveform(round(frames * 24 / fps)) if with_audio else None
    with av.open(path, mode="w") as container:
        vstream = media._add_video_stream(container, fps, width, height, crf=18, codec="H.264", preset="veryfast")
        astream = media._add_audio_stream(container, waveform, 48000) if waveform is not None else None
        for idx in range(frames):
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = min(255, 25 + idx * 3)
            arr[:, :, 1] = 80
            arr[:, :, 2] = 150
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame = frame.reformat(
                width=width,
                height=height,
                format=vstream.pix_fmt,
                dst_colorspace=vstream.codec_context.colorspace,
            )
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))
        if astream is not None:
            media._mux_audio(container, astream, waveform, 48000)


class _MockMultipartField:
    def __init__(self, name: str, data: bytes, *, filename: str | None = None, chunk_size: int = 4096):
        self.name = name
        self.filename = filename
        self._data = data
        self._offset = 0
        self._chunk_size = chunk_size
        self.read_chunk_calls = 0

    async def text(self) -> str:
        return self._data.decode("utf-8")

    async def read(self) -> bytes:
        raise AssertionError("video field must stream via read_chunk(), never field.read()")

    async def read_chunk(self, size: int = 8192) -> bytes:
        self.read_chunk_calls += 1
        if self._offset >= len(self._data):
            return b""
        step = min(size, self._chunk_size)
        chunk = self._data[self._offset : self._offset + step]
        self._offset += len(chunk)
        return chunk


class _MockMultipartReader:
    def __init__(self, fields):
        self._iter = iter(fields)

    async def next(self):
        return next(self._iter, None)


class _MockMultipartRequest:
    def __init__(self, fields, *, content_type: str = "multipart/form-data"):
        self.content_type = content_type
        self._reader = _MockMultipartReader(fields)

    async def multipart(self):
        return self._reader


class ImportedVideosRouteStatusTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-import-route-status-")
        self.seq_root = os.path.join(self.root, "h3_sequences")
        self.src_dir = os.path.join(self.root, "src")
        os.makedirs(self.seq_root, exist_ok=True)
        os.makedirs(self.src_dir, exist_ok=True)
        self.seq_name = "import_seq"
        self.folder = os.path.join(self.seq_root, self.seq_name)
        os.makedirs(self.folder, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_import_video_route_streams_multipart_and_returns_metadata(self):
        self.assertEqual(routes.IMPORT_VIDEO_ROUTE, "/h3c/timeline/import-video")
        src = os.path.join(self.src_dir, "clip_stream.mp4")
        _write_clean_mp4(src, 160, 96, frames=48, fps=24, with_audio=True)
        with open(src, "rb") as f:
            raw_bytes = f.read()
        video_field = _MockMultipartField("video", raw_bytes, filename="clip_stream.mp4", chunk_size=2048)
        req = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                _MockMultipartField("box_id", b"imp_box_1"),
                _MockMultipartField("seed", b"1337"),
                video_field,
            ]
        )

        with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
            resp = asyncio.run(routes.timeline_import_video(req))

        self.assertEqual(resp.status, 200)
        self.assertGreater(video_field.read_chunk_calls, 1)
        payload = json.loads(resp.text)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["box_id"], "imp_box_1")
        self.assertEqual(payload["frames"], 48)
        self.assertEqual(payload["width"], 160)
        self.assertEqual(payload["height"], 96)
        self.assertEqual(payload["fps"], 24)
        self.assertTrue(payload["has_audio"])
        self.assertFalse(payload["normalized"])
        self.assertEqual(payload["recommended_size"], list(imported_videos.recommended_timeline_size(160, 96)))
        self.assertIsInstance(payload["thumb"], dict)
        self.assertTrue(payload["thumb"]["filename"].endswith("_last.png"))
        self.assertEqual(payload["thumb"]["subfolder"], f"h3_sequences/{self.seq_name}")
        self.assertEqual(payload["entry"]["timeline"]["seed"], 1337)

        # Oversized upload must fail cleanly with HTTP 400 and leave zero temp files behind.
        oversized_field = _MockMultipartField("video", raw_bytes, filename="too_big.mp4", chunk_size=2048)
        bad_req = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                _MockMultipartField("box_id", b"imp_box_2"),
                oversized_field,
            ]
        )
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(imported_videos, "IMPORT_MAX_BYTES", 1024),
        ):
            bad_resp = asyncio.run(routes.timeline_import_video(bad_req))
        self.assertEqual(bad_resp.status, 400)
        bad_payload = json.loads(bad_resp.text)
        self.assertFalse(bad_payload["ok"])
        self.assertIn("error", bad_payload)
        leftovers = [f for f in os.listdir(self.folder) if f.startswith(".import") or f.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_imported_clip_stays_done_across_prompt_and_resolution_changes(self):
        src = os.path.join(self.src_dir, "real_take.mp4")
        _write_clean_mp4(src, 192, 128, frames=60, fps=24, with_audio=True)
        imported_videos.ingest_video(self.folder, src, box_id="imp1", source_name="real_take.mp4", seed=111)

        timeline_json = json.dumps(
            {
                "version": 1,
                "requires": ["imported-videos-1"],
                "boxes": [
                    {
                        "id": "imp1",
                        "frames": 60,
                        "exact": True,
                        "cut": True,
                        "imported": True,
                        "import_name": "real_take.mp4",
                        "prompt": "Edited notes and new prompt text after import",
                        "seed": 999999,
                    }
                ],
            }
        )
        with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
            status = timeline_node.request_status(
                {
                    "name": self.seq_name,
                    "timeline": timeline_json,
                    "settings": {"width": 1344, "height": 768, "context_frames": 90, "carry_audio": False},
                }
            )
        self.assertTrue(status.get("ok", True))
        self.assertIsNone(status["next"])
        self.assertEqual(status["done"], 1)
        box_status = status["boxes"][0]
        self.assertEqual(box_status["status"], "done")
        self.assertTrue(box_status["imported"])
        self.assertEqual(box_status["source_name"], "real_take.mp4")
        self.assertEqual(box_status["recommended_size"], list(imported_videos.recommended_timeline_size(192, 128)))
        self.assertEqual(box_status["video"]["width"], 192)
        self.assertEqual(box_status["video"]["height"], 128)

    def test_missing_imported_media_status_and_relink(self):
        # Simulate JSON-only project import into an empty sequence folder (Review Focus #5)
        timeline_json = json.dumps(
            {
                "version": 1,
                "requires": ["imported-videos-1"],
                "boxes": [
                    {
                        "id": "imp1",
                        "frames": 48,
                        "exact": True,
                        "cut": True,
                        "imported": True,
                        "import_name": "missing_clip.mov",
                        "prompt": "",
                    },
                    {
                        "id": "gen2",
                        "frames": 48,
                        "cut": True,
                        "prompt": "A bright coastal sunrise.",
                    },
                ],
            }
        )
        with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
            status = timeline_node.request_status(
                {
                    "name": self.seq_name,
                    "timeline": timeline_json,
                    "settings": {"width": 640, "height": 384, "context_frames": 39, "carry_audio": True},
                }
            )
        self.assertEqual(status["boxes"][0]["status"], "missing")
        self.assertTrue(status["boxes"][0]["imported"])
        self.assertEqual(status["boxes"][0]["source_name"], "missing_clip.mov")
        self.assertIn("relink", status["boxes"][0]["reason"].lower())
        self.assertEqual(status["boxes"][1]["status"], "next")
        self.assertEqual(status["next"], 2)
        self.assertEqual(status["missing"], 1)
        self.assertIn("missing_clip.mov", status.get("export_error", ""))

        # Full master video export must be cleanly refused naming the missing clip.
        with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
            build_res = timeline_node.request_video_build(
                {
                    "name": self.seq_name,
                    "timeline": timeline_json,
                    "quality": "master",
                    "settings": {"width": 640, "height": 384, "context_frames": 39, "carry_audio": True},
                }
            )
        self.assertFalse(build_res["ok"])
        self.assertIn("missing", build_res["error"].lower())

        # Direct H3 render of the missing imported box (render_box=1) must refuse with clear relink guidance.
        render_missing_json = json.dumps({**json.loads(timeline_json), "render_box": 1})
        with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
            with self.assertRaises(ValueError) as ctx:
                timeline_node.H3C_Timeline.execute(
                    name=self.seq_name,
                    clip=object(),
                    vae=object(),
                    width=640,
                    height=384,
                    context_frames="39",
                    carry_audio=True,
                    ref_image_size=1024,
                    timeline=render_missing_json,
                )
        self.assertIn("relink", str(ctx.exception).lower())

        # Relink via ingest_video with the same box_id -> status recovers cleanly to done.
        src = os.path.join(self.src_dir, "relinked.mp4")
        _write_clean_mp4(src, 160, 96, frames=48, fps=24, with_audio=False)
        imported_videos.ingest_video(self.folder, src, box_id="imp1", source_name="relinked.mp4", seed=55)

        with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
            recovered = timeline_node.request_status(
                {
                    "name": self.seq_name,
                    "timeline": timeline_json,
                    "settings": {"width": 640, "height": 384, "context_frames": 39, "carry_audio": True},
                }
            )
        self.assertEqual(recovered["boxes"][0]["status"], "done")
        self.assertEqual(recovered["boxes"][1]["status"], "next")
        self.assertEqual(recovered["next"], 2)
        self.assertEqual(recovered.get("missing", 0), 0)

    def test_continue_after_imported_clip_does_not_fail_missing_latents_guard(self):
        src = os.path.join(self.src_dir, "imp_lead.mp4")
        _write_clean_mp4(src, 160, 96, frames=72, fps=24, with_audio=False)
        imported_videos.ingest_video(self.folder, src, box_id="imp1", source_name="imp_lead.mp4", seed=10)

        timeline_json = json.dumps(
            {
                "version": 1,
                "requires": ["imported-videos-1"],
                "boxes": [
                    {
                        "id": "imp1",
                        "frames": 72,
                        "exact": True,
                        "cut": True,
                        "imported": True,
                        "import_name": "imp_lead.mp4",
                        "prompt": "",
                    },
                    {
                        "id": "cont2",
                        "frames": 56,
                        "cut": False,
                        "prompt": "The camera pans smoothly into the garden.",
                    },
                ],
            }
        )
        with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
            status = timeline_node.request_status(
                {
                    "name": self.seq_name,
                    "timeline": timeline_json,
                    "settings": {"width": 160, "height": 96, "context_frames": 39, "carry_audio": False},
                }
            )
        self.assertEqual(status["boxes"][0]["status"], "done")
        self.assertEqual(status["boxes"][1]["status"], "next")
        self.assertEqual(status["next"], 2)

        # Executing box 2 (`cut: False`) must pass the previous-clip guard and reach `_resolve_tail_carry`
        # instead of failing with "render box 1 first, or enable Cut on box 2".
        sentinel_error = RuntimeError("REACHED_TAIL_CARRY")
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(timeline_node, "_resolve_tail_carry", side_effect=sentinel_error) as tail_mock,
        ):
            with self.assertRaises(RuntimeError) as ctx:
                timeline_node.H3C_Timeline.execute(
                    name=self.seq_name,
                    clip=object(),
                    vae=object(),
                    width=160,
                    height=96,
                    context_frames="39",
                    carry_audio=False,
                    ref_image_size=1024,
                    timeline=timeline_json,
                )
        self.assertIs(ctx.exception, sentinel_error)
        tail_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
