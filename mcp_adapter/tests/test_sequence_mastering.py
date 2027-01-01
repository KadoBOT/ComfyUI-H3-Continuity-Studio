"""Offline MCP adapter tests for `h3_timeline_build_video` sequence color matching and loudness mastering."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import anyio

from h3c_mcp.server import create_server
from h3c_mcp.tools import StudioTools, Target
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class McpSequenceMasteringTest(unittest.TestCase):
    def setUp(self) -> None:
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.client = StudioClient(self.host.url, roots=[self.root])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, self.root)
        self.target = Target(kind="native", project_id="p1", timeline_node="2")
        self.rev = {"project": 1, "snapshot": 1}
        self.context = {
            "name": "native",
            "project_id": "p1",
            "timeline": {"version": 1, "boxes": [{"id": "a", "frames": 22, "seed": 1, "prompt": "Opening shot"}]},
            "settings": {},
            "story_settings": {},
            "workflow": {
                "ui": {"nodes": []},
                "api": {
                    "2": {"class_type": "H3C_Timeline", "inputs": {"timeline": "{}"}},
                    "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["2", 0]}},
                },
            },
            "prompt": {},
            "outputs": ["9"],
            "fields": {},
            "timeline_node": "2",
        }
        self.host.routes[("POST", "/h3c/agent/projects/context")] = lambda r: (200, self.context)
        self.captured_builds: list[dict] = []

        def _on_build(req):
            payload = json.loads(req["body"].decode("utf-8"))
            self.captured_builds.append(payload)
            return (200, {"ok": True, "quality": payload.get("quality", "draft")})

        self.host.routes[("POST", "/h3c/timeline/video/build")] = _on_build

    def test_default_build_video_is_backward_compatible_passthrough(self) -> None:
        res = self.tools.h3_timeline_build_video(self.target, self.rev)
        self.assertTrue(res["ok"])
        self.assertEqual(len(self.captured_builds), 1)
        body = self.captured_builds[-1]
        self.assertEqual(body["quality"], "draft")
        for opt_key in ("color_match", "loudness_preset", "declick_seams", "balance_clips"):
            self.assertNotIn(opt_key, body)

    def test_all_color_match_and_loudness_presets_forward_cleanly(self) -> None:
        for cm in ("scene_lock", "seam_grade"):
            for lp in ("streaming_-14lufs", "broadcast_-23lufs", "cinema_-27lufs"):
                self.tools.h3_timeline_build_video(
                    self.target,
                    self.rev,
                    quality="master",
                    color_match=cm,
                    loudness_preset=lp,
                    declick_seams=True,
                    balance_clips=True,
                )
                body = self.captured_builds[-1]
                self.assertEqual(body["quality"], "master")
                self.assertEqual(body["color_match"], cm)
                self.assertEqual(body["loudness_preset"], lp)
                self.assertIs(body["declick_seams"], True)
                self.assertIs(body["balance_clips"], True)

    def test_invalid_mastering_arguments_raise_studio_error(self) -> None:
        with self.assertRaises(StudioError) as ctx_cm:
            self.tools.h3_timeline_build_video(self.target, self.rev, color_match="auto")  # type: ignore[arg-type]
        self.assertEqual(ctx_cm.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as ctx_lp:
            self.tools.h3_timeline_build_video(self.target, self.rev, loudness_preset="-16lufs")  # type: ignore[arg-type]
        self.assertEqual(ctx_lp.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as ctx_ds:
            self.tools.h3_timeline_build_video(self.target, self.rev, declick_seams="yes")  # type: ignore[arg-type]
        self.assertEqual(ctx_ds.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as ctx_bc:
            self.tools.h3_timeline_build_video(self.target, self.rev, balance_clips=1)  # type: ignore[arg-type]
        self.assertEqual(ctx_bc.exception.code, "invalid_arguments")

    def test_mcp_server_schema_exposes_typed_enums_on_existing_build_tool(self) -> None:
        server = create_server(self.client)
        tools = anyio.run(server.list_tools)
        self.assertEqual(len(tools), 84)
        build_tool = next(t for t in tools if t.name == "h3_timeline_build_video")
        schema = getattr(build_tool, "input_schema", None) or getattr(build_tool, "inputSchema")
        props = schema["properties"]
        self.assertEqual(props["color_match"]["default"], "off")
        self.assertEqual(set(props["color_match"]["enum"]), {"off", "scene_lock", "seam_grade"})
        self.assertEqual(props["loudness_preset"]["default"], "off")
        self.assertEqual(
            set(props["loudness_preset"]["enum"]),
            {
                "off",
                "streaming_14",
                "podcast_16",
                "broadcast_24",
                "streaming_-14lufs",
                "broadcast_-23lufs",
                "cinema_-27lufs",
            },
        )
        self.assertEqual(props["declick_seams"]["default"], False)
        self.assertEqual(props["balance_clips"]["default"], False)

    def test_managed_build_video_forwards_mastering_flags(self) -> None:
        managed_target = Target(kind="managed", id="proj-master-1")
        captured: list[dict] = []

        def _on_managed_export(req):
            payload = json.loads(req["body"].decode("utf-8"))
            captured.append(payload)
            return (200, {"api_version": 1, "kind": "video", "mastering": {"color_match": payload.get("color_match")}})

        self.host.routes[("POST", "/h3c/api/v1/projects/proj-master-1/export")] = _on_managed_export
        res = self.tools.h3_timeline_build_video(
            managed_target,
            {"project": 5},
            quality="master",
            color_match="scene_lock",
            loudness_preset="streaming_-14lufs",
            declick_seams=True,
            balance_clips=True,
        )
        self.assertEqual(res["mastering"]["color_match"], "scene_lock")
        self.assertEqual(len(captured), 1)
        body = captured[0]
        self.assertEqual(body["kind"], "video")
        self.assertEqual(body["expected_revision"], 5)
        self.assertEqual(body["color_match"], "scene_lock")
        self.assertEqual(body["loudness_preset"], "streaming_-14lufs")
        self.assertIs(body["declick_seams"], True)
        self.assertIs(body["balance_clips"], True)


if __name__ == "__main__":
    unittest.main()
