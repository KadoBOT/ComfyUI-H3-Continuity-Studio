import asyncio
import json
import math
import os
import shutil
import tempfile
import threading
import time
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
        self.text_calls = 0
        self.bytes_read = 0

    async def text(self) -> str:
        self.text_calls += 1
        self.bytes_read += len(self._data)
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
        self.bytes_read += len(chunk)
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

        # Oversized upload must fail cleanly with HTTP 413 and leave zero temp files behind.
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
        self.assertEqual(bad_resp.status, 413)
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

    def _assert_no_import_temp_files(self):
        for directory in (self.seq_root, self.folder):
            leftovers = [f for f in os.listdir(directory) if f.startswith(".import") or f.endswith(".tmp")]
            self.assertEqual(leftovers, [], f"Leftover temp files in {directory}: {leftovers}")

    def test_import_video_offloads_file_io_to_worker_threads_without_blocking_event_loop(self):
        src = os.path.join(self.src_dir, "clip_offload.mp4")
        _write_clean_mp4(src, 160, 96, frames=24, fps=24, with_audio=False)
        with open(src, "rb") as f:
            raw_bytes = f.read()

        # Split into at least 4 chunks so multiple offloaded writes occur.
        chunk_size = max(1, len(raw_bytes) // 4)
        video_field = _MockMultipartField("video", raw_bytes, filename="clip_offload.mp4", chunk_size=chunk_size)
        req = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                _MockMultipartField("box_id", b"imp_offload_1"),
                video_field,
            ]
        )

        events = []
        write_threads = []
        open_threads = []
        close_threads = []
        cleanup_threads = []
        isfile_threads = []

        orig_open = routes._open_import_upload_temp
        orig_cleanup = routes._cleanup_import_upload_temp
        orig_ingest = imported_videos.ingest_video
        orig_isfile = os.path.isfile

        class _TrackingFile:
            def __init__(self, inner):
                self._inner = inner

            def write(self, data):
                write_threads.append(threading.get_ident())
                events.append("write")
                time.sleep(0.02)
                return self._inner.write(data)

            def close(self):
                close_threads.append(threading.get_ident())
                events.append("close")
                return self._inner.close()

            @property
            def closed(self):
                return self._inner.closed

        def tracked_open(stage_dir):
            open_threads.append(threading.get_ident())
            events.append("open")
            out_f, tmp_path = orig_open(stage_dir)
            return _TrackingFile(out_f), tmp_path

        def tracked_cleanup(tmp_path):
            cleanup_threads.append(threading.get_ident())
            events.append("cleanup")
            return orig_cleanup(tmp_path)

        def tracked_ingest(*args, **kwargs):
            events.append("ingest")
            return orig_ingest(*args, **kwargs)

        def tracked_isfile(path):
            if str(path).endswith("_last.png"):
                isfile_threads.append(threading.get_ident())
                events.append("isfile")
            return orig_isfile(path)

        async def _scenario():
            loop_thread = threading.get_ident()
            ticks = 0
            done = False

            async def _ticker():
                nonlocal ticks
                while not done:
                    ticks += 1
                    await asyncio.sleep(0.005)

            ticker_task = asyncio.create_task(_ticker())
            try:
                resp = await routes.timeline_import_video(req)
            finally:
                done = True
                await ticker_task
            return loop_thread, ticks, resp

        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(routes, "_open_import_upload_temp", side_effect=tracked_open),
            mock.patch.object(routes, "_cleanup_import_upload_temp", side_effect=tracked_cleanup),
            mock.patch.object(imported_videos, "ingest_video", side_effect=tracked_ingest),
            mock.patch.object(os.path, "isfile", side_effect=tracked_isfile),
        ):
            loop_thread, ticks, resp = asyncio.run(_scenario())

        self.assertEqual(resp.status, 200)
        payload = json.loads(resp.text)
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(len(write_threads), 2)
        self.assertTrue(all(tid != loop_thread for tid in open_threads))
        self.assertTrue(all(tid != loop_thread for tid in write_threads))
        self.assertTrue(all(tid != loop_thread for tid in close_threads))
        self.assertTrue(all(tid != loop_thread for tid in cleanup_threads))
        self.assertTrue(isfile_threads and all(tid != loop_thread for tid in isfile_threads))
        self.assertGreaterEqual(ticks, 2, "Event loop should keep ticking while upload chunks write on worker threads")
        self.assertLess(events.index("close"), events.index("ingest"))
        self.assertLess(events.index("close"), events.index("cleanup"))
        self._assert_no_import_temp_files()

    def test_import_video_invalid_fields_and_oversized_leave_no_temp_files(self):
        cases = [
            (
                "wrong_content_type",
                _MockMultipartRequest([], content_type="application/json"),
                "multipart/form-data",
            ),
            (
                "invalid_seed",
                _MockMultipartRequest(
                    [
                        _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                        _MockMultipartField("box_id", b"imp_bad_seed"),
                        _MockMultipartField("seed", b"not-an-int"),
                    ]
                ),
                "invalid seed",
            ),
            (
                "duplicate_video",
                _MockMultipartRequest(
                    [
                        _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                        _MockMultipartField("box_id", b"imp_dup"),
                        _MockMultipartField("video", b"1234", filename="a.mp4", chunk_size=2),
                        _MockMultipartField("video", b"5678", filename="b.mp4", chunk_size=2),
                    ]
                ),
                "multiple video fields",
            ),
            (
                "invalid_box_id",
                _MockMultipartRequest(
                    [
                        _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                        _MockMultipartField("box_id", b"../bad box!"),
                        _MockMultipartField("video", b"1234", filename="a.mp4", chunk_size=2),
                    ]
                ),
                "invalid clip ID",
            ),
            (
                "empty_video",
                _MockMultipartRequest(
                    [
                        _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                        _MockMultipartField("box_id", b"imp_empty"),
                        _MockMultipartField("video", b"", filename="empty.mp4"),
                    ]
                ),
                "non-empty video",
            ),
        ]

        for label, req, expected_substr in cases:
            with self.subTest(case=label):
                with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
                    resp = asyncio.run(routes.timeline_import_video(req))
                self.assertEqual(resp.status, 400)
                payload = json.loads(resp.text)
                self.assertFalse(payload["ok"])
                self.assertIn(expected_substr, payload["error"])
                self._assert_no_import_temp_files()

    def test_import_video_cancellation_during_read_and_write_closes_and_cleans_up(self):
        orig_open = routes._open_import_upload_temp
        orig_cleanup = routes._cleanup_import_upload_temp

        # Case 1: Client cancels mid-stream while awaiting field.read_chunk.
        read_events = []
        opened_files = []

        class _CancellingField(_MockMultipartField):
            async def read_chunk(self, size: int = 8192) -> bytes:
                if self.read_chunk_calls == 1:
                    raise asyncio.CancelledError()
                return await super().read_chunk(size)

        class _OrderFile:
            def __init__(self, inner, event_log):
                self._inner = inner
                self._log = event_log

            def write(self, data):
                self._log.append("write")
                return self._inner.write(data)

            def close(self):
                self._log.append("close")
                return self._inner.close()

            @property
            def closed(self):
                return self._inner.closed

        def _open_for_read_cancel(stage_dir):
            out_f, tmp_path = orig_open(stage_dir)
            wrapped = _OrderFile(out_f, read_events)
            opened_files.append(wrapped)
            return wrapped, tmp_path

        def _cleanup_for_read_cancel(tmp_path):
            read_events.append("cleanup")
            return orig_cleanup(tmp_path)

        req_read_cancel = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                _MockMultipartField("box_id", b"imp_cancel_read"),
                _CancellingField("video", b"abcdef123456", filename="cancel.mp4", chunk_size=4),
            ]
        )

        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(routes, "_open_import_upload_temp", side_effect=_open_for_read_cancel),
            mock.patch.object(routes, "_cleanup_import_upload_temp", side_effect=_cleanup_for_read_cancel),
        ):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(routes.timeline_import_video(req_read_cancel))

        self.assertEqual(len(opened_files), 1)
        self.assertTrue(opened_files[0].closed)
        self.assertLess(read_events.index("close"), read_events.index("cleanup"))
        self._assert_no_import_temp_files()

        # Case 2: Task is cancelled while out_f.write is actively running on a worker thread.
        write_events = []
        write_started = threading.Event()
        release_write = threading.Event()
        write_files = []

        class _BlockingWriteFile:
            def __init__(self, inner):
                self._inner = inner

            def write(self, data):
                write_events.append("write_start")
                write_started.set()
                release_write.wait(timeout=5.0)
                res = self._inner.write(data)
                write_events.append("write_end")
                return res

            def close(self):
                write_events.append("close")
                return self._inner.close()

            @property
            def closed(self):
                return self._inner.closed

        def _open_for_write_cancel(stage_dir):
            out_f, tmp_path = orig_open(stage_dir)
            wrapped = _BlockingWriteFile(out_f)
            write_files.append(wrapped)
            return wrapped, tmp_path

        def _cleanup_for_write_cancel(tmp_path):
            write_events.append("cleanup")
            return orig_cleanup(tmp_path)

        req_write_cancel = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", self.seq_name.encode("utf-8")),
                _MockMultipartField("box_id", b"imp_cancel_write"),
                _MockMultipartField("video", b"abcdef123456", filename="cancel_write.mp4", chunk_size=4),
            ]
        )

        async def _cancel_during_write():
            task = asyncio.create_task(routes.timeline_import_video(req_write_cancel))
            while not write_started.is_set():
                await asyncio.sleep(0.005)
            task.cancel()
            await asyncio.sleep(0.01)
            release_write.set()
            await task

        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(routes, "_open_import_upload_temp", side_effect=_open_for_write_cancel),
            mock.patch.object(routes, "_cleanup_import_upload_temp", side_effect=_cleanup_for_write_cancel),
        ):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(_cancel_during_write())

        self.assertEqual(len(write_files), 1)
        self.assertTrue(write_files[0].closed)
        self.assertEqual(write_events, ["write_start", "write_end", "close", "cleanup"])
        self._assert_no_import_temp_files()

    def test_open_import_upload_temp_closes_fd_and_unlinks_on_fdopen_error(self):
        closed_fds = []
        orig_close = os.close

        def spy_close(fd):
            closed_fds.append(fd)
            return orig_close(fd)

        with (
            mock.patch.object(os, "fdopen", side_effect=OSError("fdopen failed")),
            mock.patch.object(os, "close", side_effect=spy_close),
        ):
            with self.assertRaises(OSError):
                routes._open_import_upload_temp(self.seq_root)

        self.assertEqual(len(closed_fds), 1)
        self._assert_no_import_temp_files()

    def test_import_video_bounds_text_fields_without_unbounded_text_call(self):
        oversized_bytes = b"A" * (2 * 1024 * 1024)
        for field_name in ("sequence", "box_id", "filename", "seed"):
            with self.subTest(field=field_name):
                part = _MockMultipartField(field_name, oversized_bytes, chunk_size=4096)
                req = _MockMultipartRequest([part])
                with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
                    resp = asyncio.run(routes.timeline_import_video(req))
                self.assertEqual(resp.status, 413)
                self.assertEqual(part.text_calls, 0)
                self.assertLessEqual(part.bytes_read, 65536)
                payload = json.loads(resp.text)
                self.assertFalse(payload["ok"])
                self.assertIn("exceeds maximum size", payload["error"])
                self._assert_no_import_temp_files()

    def test_import_video_rejects_invalid_utf8_in_text_fields(self):
        for field_name in ("sequence", "box_id", "filename", "seed"):
            with self.subTest(field=field_name):
                part = _MockMultipartField(field_name, b"\xff\xfeinvalid", chunk_size=64)
                req = _MockMultipartRequest([part])
                with mock.patch.object(continuity, "sequences_root", return_value=self.seq_root):
                    resp = asyncio.run(routes.timeline_import_video(req))
                self.assertEqual(resp.status, 400)
                self.assertEqual(part.text_calls, 0)
                payload = json.loads(resp.text)
                self.assertFalse(payload["ok"])
                self.assertIn("UTF-8", payload["error"])
                self._assert_no_import_temp_files()

    def test_import_video_bounds_unknown_fields_and_cleans_up_temp_file_on_cumulative_overflow(self):
        # Case 1: Single oversized unknown multipart field aborts early with HTTP 413.
        unknown_part = _MockMultipartField("unknown_extra", b"B" * (256 * 1024), chunk_size=16384)
        req = _MockMultipartRequest([unknown_part])
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(imported_videos, "IMPORT_MAX_BYTES", 65536),
        ):
            resp = asyncio.run(routes.timeline_import_video(req))
        self.assertEqual(resp.status, 413)
        self.assertLessEqual(unknown_part.bytes_read, 65536 + 65536)
        payload = json.loads(resp.text)
        self.assertFalse(payload["ok"])
        self.assertIn("exceeds maximum size", payload["error"])
        self._assert_no_import_temp_files()

        # Case 2: Valid video chunk followed by a trailing unknown field pushing cumulative bytes
        # past IMPORT_MAX_BYTES must abort early, return HTTP 413, and delete the staged temp file.
        seq_bytes = self.seq_name.encode("utf-8")
        box_bytes = b"imp_cum_1"
        video_part = _MockMultipartField("video", b"V" * 40000, filename="clip.mp4", chunk_size=16384)
        trailing_part = _MockMultipartField("extra_trailer", b"X" * (128 * 1024), chunk_size=16384)
        req_cum = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", seq_bytes),
                _MockMultipartField("box_id", box_bytes),
                video_part,
                trailing_part,
            ]
        )
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(imported_videos, "IMPORT_MAX_BYTES", 65536),
        ):
            resp_cum = asyncio.run(routes.timeline_import_video(req_cum))
        self.assertEqual(resp_cum.status, 413)
        expected_trailing_read = 65536 - (len(seq_bytes) + len(box_bytes) + 40000) + 1
        self.assertLess(trailing_part.bytes_read, 40000)
        self.assertEqual(trailing_part.bytes_read, expected_trailing_read)
        payload_cum = json.loads(resp_cum.text)
        self.assertFalse(payload_cum["ok"])
        self.assertIn("exceeds maximum size", payload_cum["error"])
        self._assert_no_import_temp_files()

    def test_import_video_trailing_text_field_cumulative_budget_and_cleanup(self):
        seq_bytes = self.seq_name.encode("utf-8")
        box_bytes = b"imp_trail_1"
        video_bytes = b"V" * 8192
        exact_limit = len(seq_bytes) + len(box_bytes) + len(video_bytes)

        # (a1) remaining == 0 with an empty trailing text field is allowed.
        empty_seed = _MockMultipartField("seed", b"", chunk_size=64)
        req_empty = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", seq_bytes),
                _MockMultipartField("box_id", box_bytes),
                _MockMultipartField("video", video_bytes, filename="clip.mp4", chunk_size=4096),
                empty_seed,
            ]
        )
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(imported_videos, "IMPORT_MAX_BYTES", exact_limit),
            mock.patch.object(
                imported_videos,
                "ingest_video",
                return_value={"ok": True, "entry": {"stem": "imp_trail_1", "created": "1"}},
            ) as ingest_mock,
        ):
            resp_empty = asyncio.run(routes.timeline_import_video(req_empty))
        self.assertEqual(resp_empty.status, 200)
        self.assertEqual(empty_seed.text_calls, 0)
        self.assertEqual(empty_seed.bytes_read, 0)
        self.assertTrue(json.loads(resp_empty.text)["ok"])
        ingest_mock.assert_called_once()
        self._assert_no_import_temp_files()

        # (a2) remaining == 0 with a non-empty trailing text field -> HTTP 413 + temp cleanup.
        nonempty_seed = _MockMultipartField("seed", b"42" * 2048, chunk_size=512)
        req_zero_overflow = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", seq_bytes),
                _MockMultipartField("box_id", box_bytes),
                _MockMultipartField("video", video_bytes, filename="clip.mp4", chunk_size=4096),
                nonempty_seed,
            ]
        )
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(imported_videos, "IMPORT_MAX_BYTES", exact_limit),
        ):
            resp_zero = asyncio.run(routes.timeline_import_video(req_zero_overflow))
        self.assertEqual(resp_zero.status, 413)
        self.assertEqual(nonempty_seed.text_calls, 0)
        self.assertLessEqual(nonempty_seed.bytes_read, 1024)
        payload_zero = json.loads(resp_zero.text)
        self.assertFalse(payload_zero["ok"])
        self.assertIn(f"imported video exceeds maximum size of {exact_limit} bytes", payload_zero["error"])
        self._assert_no_import_temp_files()

        # (b) 0 < remaining < 4096 overflow -> HTTP 413 reporting cumulative limit + temp cleanup.
        partial_limit = exact_limit + 64
        trailing_filename = _MockMultipartField("filename", b"F" * 512, chunk_size=64)
        req_partial = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", seq_bytes),
                _MockMultipartField("box_id", box_bytes),
                _MockMultipartField("video", video_bytes, filename="clip.mp4", chunk_size=4096),
                trailing_filename,
            ]
        )
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(imported_videos, "IMPORT_MAX_BYTES", partial_limit),
        ):
            resp_partial = asyncio.run(routes.timeline_import_video(req_partial))
        self.assertEqual(resp_partial.status, 413)
        self.assertEqual(trailing_filename.text_calls, 0)
        self.assertLessEqual(trailing_filename.bytes_read, 128)
        payload_partial = json.loads(resp_partial.text)
        self.assertFalse(payload_partial["ok"])
        self.assertIn(f"imported video exceeds maximum size of {partial_limit} bytes", payload_partial["error"])
        self.assertNotIn("64 bytes", payload_partial["error"])
        self._assert_no_import_temp_files()

        # (c) Trailing invalid UTF-8 text field after video -> HTTP 400 + temp cleanup.
        bad_utf8_part = _MockMultipartField("filename", b"\xff\xfeinvalid", chunk_size=64)
        req_utf8 = _MockMultipartRequest(
            [
                _MockMultipartField("sequence", seq_bytes),
                _MockMultipartField("box_id", box_bytes),
                _MockMultipartField("video", video_bytes, filename="clip.mp4", chunk_size=4096),
                bad_utf8_part,
            ]
        )
        with (
            mock.patch.object(continuity, "sequences_root", return_value=self.seq_root),
            mock.patch.object(imported_videos, "IMPORT_MAX_BYTES", exact_limit + 1024),
        ):
            resp_utf8 = asyncio.run(routes.timeline_import_video(req_utf8))
        self.assertEqual(resp_utf8.status, 400)
        self.assertEqual(bad_utf8_part.text_calls, 0)
        payload_utf8 = json.loads(resp_utf8.text)
        self.assertFalse(payload_utf8["ok"])
        self.assertIn("UTF-8", payload_utf8["error"])
        self._assert_no_import_temp_files()


if __name__ == "__main__":
    unittest.main()
