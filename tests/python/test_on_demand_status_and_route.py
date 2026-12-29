"""Tests for read-only Timeline status, manifest-only video_export metadata, and POST /h3c/timeline/video/build."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import media, nodes, partial_video, routes, store, takes, timeline as rules, timeline_node, track_output, tracks  # noqa: E402
from tests.python.helpers import box, document, parse  # noqa: E402
from tests.python.test_on_demand_video_core import RATE, _write_continuing_pair  # noqa: E402
from tests.python.test_partial_video import SOURCE_SIZE, coded  # noqa: E402


class OnDemandStatusAndRouteTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-ondemand-status-")
        self.name = os.path.basename(self.folder)
        patchers = [
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **kw: None),
            mock.patch("h3_continuity.nodes.sequences_root", return_value=os.path.dirname(self.folder)),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        nodes.wait_full_video(self.folder, 30)
        shutil.rmtree(self.folder, ignore_errors=True)

    def _body(self, boxes, **extra):
        return {
            "name": self.name,
            "timeline": json.dumps(document(boxes, **extra)),
            "settings": {"width": 32, "height": 32, "context_frames": 5, "carry_audio": True, "audio_context_frames": 0},
        }

    def test_takes_status_never_starts_builds_or_opens_videos(self):
        _write_continuing_pair(self.folder, with_overlap=True, context=5)
        body = self._body([box("a", 22), box("b", 17)])

        with mock.patch.object(media, "build_full_video") as spy_build, \
                mock.patch.object(partial_video, "start_build") as spy_partial, \
                mock.patch.object(track_output, "build") as spy_track, \
                mock.patch.object(av, "open", side_effect=AssertionError("av.open forbidden during status")):
            st = takes.status(body)

        self.assertTrue(st["ok"], st)
        spy_build.assert_not_called()
        spy_partial.assert_not_called()
        spy_track.assert_not_called()
        self.assertIsNone(st["full_video"])
        ve = st["video_export"]
        self.assertEqual(ve["mode"], "full")
        self.assertTrue(ve["can_build"])
        self.assertFalse(ve["ready"])
        self.assertIsNone(ve["quality"])
        self.assertFalse(ve["master_ready"])
        self.assertTrue(ve["needs_master"])
        self.assertFalse(ve["building"])
        self.assertEqual((ve["boxes"], ve["total"]), (2, 2))

        # Incomplete timeline: video_so_far must NOT build on status either.
        body_incomplete = self._body([box("a", 22), box("b", 17), box("c", 17)])
        with mock.patch.object(media, "build_full_video") as spy_build, \
                mock.patch.object(av, "open", side_effect=AssertionError("av.open forbidden during status")):
            st_inc = takes.status(body_incomplete)
        spy_build.assert_not_called()
        self.assertNotIn("preview_video", st_inc)
        self.assertEqual(st_inc["video_export"]["mode"], "so_far")
        self.assertTrue(st_inc["video_export"]["can_build"])
        self.assertEqual((st_inc["video_export"]["boxes"], st_inc["video_export"]["total"]), (2, 3))

        # Partial video_slices timeline: must NOT build synchronously on status either.
        partial_video.keep_source(self.folder, self.name, "video1", {"video1": coded(60, 1, SOURCE_SIZE)},
                                  {}, SOURCE_SIZE, SOURCE_SIZE, lambda s: s)
        body_partial = self._body([box("a", 22), box("b", 17), box("c", 17)], video_slices=["video1"])
        with mock.patch.object(media, "build_full_video") as spy_build, \
                mock.patch.object(partial_video, "start_build") as spy_partial, \
                mock.patch.object(timeline_node, "status_test", return_value=(lambda idx, entry: True, {})):
            st_part = takes.status(body_partial)
        spy_build.assert_not_called()
        spy_partial.assert_not_called()
        self.assertNotIn("partial_video", st_part)
        self.assertEqual(st_part["video_export"]["mode"], "partial")
        self.assertTrue(st_part["video_export"]["can_build"])

    def test_finish_does_not_auto_join(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        parsed = parse([box("a", 22), box("b", 17)])
        with mock.patch.object(nodes, "rebuild_full_video") as spy_rebuild:
            out = timeline_node.H3C_Timeline.finish(self.name, self.folder, parsed, manifest, lambda i, e: True)
        spy_rebuild.assert_not_called()
        st = out.ui["h3c_timeline"][0]
        self.assertIsNone(st["full_video"])
        self.assertTrue(st["video_export"]["can_build"])
        self.assertFalse(st["video_export"]["ready"])

    def test_request_video_build_draft_then_master_flow(self):
        _write_continuing_pair(self.folder, with_overlap=True, context=5)
        body = self._body([box("a", 22), box("b", 17)])

        started = timeline_node.request_video_build({**body, "quality": "draft"})
        self.assertTrue(started["ok"], started)
        self.assertTrue(started["video_export"]["building"] or started["video_export"]["ready"])
        nodes.wait_full_video(self.folder, 30)

        after_draft = takes.status(body)
        self.assertIsNotNone(after_draft["full_video"])
        self.assertEqual(after_draft["full_video"]["filename"], f"{self.name}_draft.mp4")
        ve = after_draft["video_export"]
        self.assertEqual(ve["quality"], "draft")
        self.assertTrue(ve["ready"])
        self.assertFalse(ve["master_ready"])
        self.assertTrue(ve["needs_master"])
        self.assertFalse(ve["building"])

        # Now request master.
        started_master = timeline_node.request_video_build({**body, "quality": "master"})
        self.assertTrue(started_master["ok"], started_master)
        nodes.wait_full_video(self.folder, 30)

        after_master = takes.status(body)
        self.assertEqual(after_master["full_video"]["filename"], f"{self.name}_full.mp4")
        ve_m = after_master["video_export"]
        self.assertEqual(ve_m["quality"], "master")
        self.assertTrue(ve_m["ready"])
        self.assertTrue(ve_m["master_ready"])
        self.assertFalse(ve_m["needs_master"])

        # Subsequent draft request is a no-op returning current master.
        with mock.patch.object(media, "build_full_video") as spy:
            again = timeline_node.request_video_build({**body, "quality": "draft"})
        spy.assert_not_called()
        self.assertEqual(again["full_video"]["filename"], f"{self.name}_full.mp4")
        self.assertEqual(again["video_export"]["quality"], "master")

    def test_needs_master_false_for_zero_seam_matching_manifest_and_flips_on_extradata_fallback(self):
        _write_continuing_pair(self.folder, with_overlap=False, context=0)
        body = self._body([box("a", 22, cut=True), box("b", 22, cut=True)])

        with mock.patch.object(av, "open", side_effect=AssertionError("av.open forbidden during status")):
            st = takes.status(body)
        self.assertFalse(st["video_export"]["needs_master"])

        orig_build = media.build_full_video

        def fake_mismatch(path, videos, audio, crf, size=None, temporary=None, *, seams=None, preset="medium", report=None, **extra):
            written, note = orig_build(path, videos, audio, crf, size=size, temporary=temporary, seams=seams, preset=preset, **extra)
            if isinstance(report, dict):
                report["copy"] = False
                report["blended_seams"] = 0
            return written, note

        with mock.patch.object(media, "build_full_video", side_effect=fake_mismatch):
            timeline_node.request_video_build({**body, "quality": "draft"})
            nodes.wait_full_video(self.folder, 30)

        st2 = takes.status(body)
        self.assertEqual(st2["video_export"]["quality"], "draft")
        self.assertFalse(st2["video_export"]["master_ready"])
        self.assertTrue(st2["video_export"]["needs_master"])

    def test_master_rejected_on_incomplete_timeline(self):
        _write_continuing_pair(self.folder, with_overlap=True, context=5)
        body = self._body([box("a", 22), box("b", 17), box("c", 17)])
        res = timeline_node.request_video_build({**body, "quality": "master"})
        self.assertFalse(res["ok"])
        self.assertIn("Render every clip", res["error"])

    def test_include_cached_videos_false_omits_native_video_descriptors(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        nodes.rebuild_full_video(self.folder, self.name, manifest, 16, kind="draft")
        nodes.rebuild_full_video(self.folder, self.name, store.load_manifest(self.folder), 16, kind="full")
        body = self._body([box("a", 22), box("b", 17)])
        st = timeline_node.request_status(body, materialize=False, include_cached_videos=False)
        self.assertIsNone(st["full_video"])
        self.assertNotIn("preview_video", st)
        self.assertNotIn("partial_video", st)
        self.assertNotIn("video_export", st)

    def test_route_registered_and_dispatches(self):
        self.assertEqual(routes.VIDEO_BUILD_ROUTE, "/h3c/timeline/video/build")
        _write_continuing_pair(self.folder, with_overlap=False, context=0)
        body = self._body([box("a", 22, cut=True), box("b", 22, cut=True)])

        class FakeRequest:
            def __init__(self, payload):
                self._payload = payload
            async def json(self):
                if isinstance(self._payload, Exception):
                    raise self._payload
                return self._payload

        resp = asyncio.run(routes.timeline_video_build(FakeRequest({**body, "quality": "draft"})))
        data = json.loads(resp.text)
        self.assertTrue(data["ok"], data)
        nodes.wait_full_video(self.folder, 30)

        bad = asyncio.run(routes.timeline_video_build(FakeRequest(ValueError("bad json"))))
        bad_data = json.loads(bad.text)
        self.assertFalse(bad_data["ok"])

    def test_request_video_build_surfaces_sync_plan_error_and_handles_in_lock_exceptions(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        # Remove clip 2's mp4 on disk so _plan_full_video rejects synchronously.
        os.remove(os.path.join(self.folder, manifest["segments"][1]["video"]["file"]))
        body = self._body([box("a", 22), box("b", 17)])
        res = timeline_node.request_video_build({**body, "quality": "draft"})
        self.assertFalse(res["ok"], f"sync plan failure must not silently return ok=True with empty error: {res}")
        self.assertTrue(res.get("error"))

        # An unexpected ValueError inside sequence_lock must return {ok: False, error} cleanly instead of crashing.
        with mock.patch("h3_continuity.audio_tracks.soundtrack_sources", side_effect=ValueError("bad soundtrack")):
            res2 = timeline_node.request_video_build({**body, "quality": "draft"})
        self.assertFalse(res2["ok"])
        self.assertIn("bad soundtrack", res2["error"])


if __name__ == "__main__":
    unittest.main()
