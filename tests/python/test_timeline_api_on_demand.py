"""Tests for Timeline API v1 isolation, synchronous master artifact delivery, and external_timeline master build."""

import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import nodes, store, timeline_node  # noqa: E402
from h3_continuity.timeline_api import artifacts, native_queue, planning, service  # noqa: E402
from tests.python.helpers import box, document  # noqa: E402
from tests.python.test_on_demand_video_core import _write_continuing_pair  # noqa: E402


def _load_external_timeline():
    path = Path(__file__).resolve().parents[2] / "examples" / "external_timeline.py"
    spec = importlib.util.spec_from_file_location("external_timeline_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TimelineApiIsolationTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-api-ondemand-")
        self.seq_name = "api_seq_test"
        self.folder = os.path.join(self.root, self.seq_name)
        os.makedirs(self.folder, exist_ok=True)
        patchers = [
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **kw: None),
            mock.patch("h3_continuity.nodes.sequences_root", return_value=self.root),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        nodes.wait_full_video(self.folder, 30)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_get_project_never_leaks_native_draft_or_preview_videos(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        nodes.rebuild_full_video(self.folder, self.seq_name, manifest, 16, kind="draft")
        nodes.rebuild_full_video(self.folder, self.seq_name, store.load_manifest(self.folder), 16, kind="full")

        tl_doc = document([box("a", 22), box("b", 17)])
        body = {
            "name": self.seq_name,
            "timeline": json.dumps(tl_doc),
            "settings": {"width": 32, "height": 32, "context_frames": 5, "carry_audio": True, "audio_context_frames": 0},
        }
        st = planning.native_status(body)
        self.assertIsNone(st["full_video"], "planning.native_status must not leak native full/draft /view descriptors")
        self.assertNotIn("preview_video", st)
        self.assertNotIn("partial_video", st)
        self.assertNotIn("video_export", st)

        # Also check TimelineService.get_project() strips any unmanaged native video fields.
        project = {
            "api_version": 1, "id": "proj_1", "revision": 1, "name": "Test", "sequence": self.seq_name,
            "profile": "native-turbo4", "profile_sha256": "abc", "created": "2026-12-03T00:00:00",
            "active_job": None, "timeline": tl_doc, "settings": body["settings"], "assets": [],
            "prepared": {"timeline": tl_doc, "settings": body["settings"], "boxes": [], "fingerprint": "fp"},
        }
        fake_records = mock.MagicMock()
        fake_records.get_project.return_value = project
        fake_records.latest_completed_job.return_value = None
        fake_planner = mock.MagicMock()
        fake_planner.native_status.return_value = {
            "ok": True,
            "full_video": {"filename": "seq_draft.mp4", "subfolder": "h3_sequences/s", "type": "output"},
            "preview_video": {"file": {"filename": "seq_sofar.mp4"}},
            "partial_video": {"file": {"filename": "seq_partial.mp4"}},
            "video_export": {"mode": "full", "can_build": True},
        }
        svc = service.TimelineAPI(fake_records, mock.MagicMock(), mock.MagicMock(), planner=fake_planner)
        dto = svc.get_project("proj_1")
        self.assertIsNone(dto["status"]["full_video"])
        self.assertNotIn("preview_video", dto["status"])
        self.assertNotIn("partial_video", dto["status"])
        self.assertNotIn("video_export", dto["status"])

    def test_native_queue_status_supports_synchronous_master_under_sequence_lock(self):
        _write_continuing_pair(self.folder, with_overlap=True, context=5)
        tl_doc = document([box("a", 22), box("b", 17)])
        project = {
            "sequence": self.seq_name,
            "prepared": {
                "timeline": tl_doc,
                "settings": {"width": 32, "height": 32, "context_frames": 5, "carry_audio": True, "audio_context_frames": 0},
            },
        }
        queue = native_queue.NativeQueue.__new__(native_queue.NativeQueue)
        # Must build master synchronously even while nodes.SEQUENCE_LOCK is already held (as in artifacts.collect).
        with nodes.SEQUENCE_LOCK:
            current = queue.status(project, materialize=True, background_video=False)
        self.assertTrue(current["ok"], current)
        self.assertIsNotNone(current["full_video"], "synchronous materialize must deliver master immediately")
        self.assertEqual(current["full_video"]["filename"], f"{self.seq_name}_full.mp4")
        self.assertEqual(current["video_export"]["quality"], "master")

    def test_external_timeline_requests_master_video_build(self):
        ext = _load_external_timeline()
        calls = []

        class FakeHttp:
            def __init__(self):
                self.polls = 0

            def request(self, path, payload=None):
                calls.append((path, payload))
                if path == "/h3c/timeline/video/build":
                    return {"ok": True, "full_video": None, "full_video_building": True,
                            "video_export": {"mode": "full", "ready": False, "master_ready": False, "building": True}}
                if path == "/h3c/timeline/status":
                    self.polls += 1
                    if self.polls == 1:
                        return {"ok": True, "full_video": None, "full_video_building": True,
                                "video_export": {"mode": "full", "ready": False, "master_ready": False, "building": True}}
                    return {"ok": True, "full_video": {"filename": "seq_full.mp4", "subfolder": "h3_sequences/seq", "type": "output"},
                            "full_video_building": False,
                            "video_export": {"mode": "full", "ready": True, "quality": "master", "master_ready": True, "building": False}}
                raise AssertionError(f"unexpected path {path}")

        status_body = {"name": "seq", "timeline": "{}", "settings": {}}
        result = ext.ensure_master_video(FakeHttp(), status_body, interval=0.01)
        self.assertEqual(calls[0][0], "/h3c/timeline/video/build")
        self.assertEqual(calls[0][1]["quality"], "master")
        self.assertEqual(result["full_video"]["filename"], "seq_full.mp4")

    def test_external_timeline_rejects_draft_when_master_build_fails(self):
        ext = _load_external_timeline()

        class FailingMasterWithDraftHttp:
            def request(self, path, payload=None):
                return {
                    "ok": True,
                    "full_video": {"filename": "seq_draft.mp4", "subfolder": "h3_sequences/seq", "type": "output"},
                    "full_video_building": False,
                    "export_error": "master encode failed",
                    "video_export": {
                        "mode": "full", "ready": True, "quality": "draft",
                        "master_ready": False, "needs_master": True, "building": False,
                    },
                }

        with self.assertRaises(ext.ClientError):
            ext.ensure_master_video(FailingMasterWithDraftHttp(), {"name": "seq", "timeline": "{}", "settings": {}}, interval=0.01)


if __name__ == "__main__":
    unittest.main()
