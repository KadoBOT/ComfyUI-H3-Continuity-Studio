"""Unit tests for Phase 3B RC.1 MCP parity: identity matrix, checkpoint diff/cherry-pick, preflight forwarding, and interchange formats."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import anyio

from h3c_mcp.server import create_server
from h3c_mcp.tools import StudioTools, Target, VideoSelection
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class Rc1McpParityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = StudioClient(self.host.url, roots=[self.root])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, self.root)
        self.native_target = Target(kind="native", project_id="p_rc1", timeline_node="2")
        self.managed_target = Target(kind="managed", id="proj-rc1")
        self.native_rev = {"project": 4, "snapshot": 2}
        self.managed_rev = {"project": 7}
        self.context = {
            "name": "rc1_seq",
            "project_id": "p_rc1",
            "timeline": {
                "version": 1,
                "boxes": [
                    {"id": "b1", "frames": 39, "seed": 1, "prompt": "Scene A opening"},
                    {"id": "b2", "frames": 34, "seed": 2, "cut": False, "prompt": "Scene A cont"},
                ],
            },
            "settings": {"width": 960, "height": 544, "context_frames": 22},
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
            "native_status": {
                "boxes": [
                    {"id": "b1", "status": "outdated", "index": 1},
                    {"id": "b2", "status": "missing", "index": 2},
                ],
                "bridges": [],
            },
        }
        self.host.routes[("POST", "/h3c/agent/projects/context")] = lambda _r: (200, self.context)

    def test_identity_matrix_by_project_id_timeline_and_target(self) -> None:
        seen: list[dict] = []

        def handle_matrix(req):
            body = json.loads(req["body"].decode("utf-8"))
            seen.append(body)
            resp = {
                "ok": True,
                "sequence": body.get("name") or "rc1_seq",
                "total_clips": 2,
                "rendered_clips": 2,
                "missing_box_ids": [],
                "drifted": True,
                "drift_onset_index": 1,
                "drift_onset_box_id": "b2",
                "flagged_indices": [1],
                "flagged_box_ids": ["b2"],
                "box_ids": ["b1", "b2"],
                "scene_matrix": [[1.0, 0.72], [0.72, 1.0]],
                "clips": [],
                "scene_runs": [],
                "location_clusters": {},
                "cast_clusters": {},
                "alerts": [{"box_id": "b2", "kind": "cusum_drift"}],
                "recommendations": [{"box_id": "b2", "recommended_memory": "framepack"}],
            }
            if body.get("apply_anchors"):
                resp["patched_timeline"] = {"version": 1, "boxes": [{"id": "b1"}, {"id": "b2", "memory": "framepack"}]}
            return 200, resp

        self.host.routes[("POST", "/h3c/timeline/identity-matrix")] = handle_matrix

        # 1. Direct project_id call (no dummy target)
        res1 = self.tools.h3_continuity_identity_matrix(
            project_id="p_rc1",
            cusum_allowance=0.05,
            cusum_threshold=0.15,
            apply_anchors=True,
            only_drifted=False,
        )
        self.assertTrue(res1["drifted"])
        self.assertEqual(res1["drift_onset_box_id"], "b2")
        self.assertIn("patched_timeline", res1)
        self.assertEqual(seen[-1]["project_id"], "p_rc1")
        self.assertEqual(seen[-1]["cusum_allowance"], 0.05)
        self.assertEqual(seen[-1]["cusum_threshold"], 0.15)
        self.assertIs(seen[-1]["apply_anchors"], True)
        self.assertIs(seen[-1]["only_drifted"], False)
        self.assertNotIn("context_frames", seen[-1])

        # 2. Revision-checked native Target resolves context timeline/name/settings
        res2 = self.tools.h3_continuity_identity_matrix(
            target=self.native_target,
            expected_revision=self.native_rev,
            context_frames=39,
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(seen[-1]["name"], "rc1_seq")
        self.assertEqual(seen[-1]["settings"]["context_frames"], 22)
        self.assertEqual(seen[-1]["context_frames"], 39)
        self.assertEqual(len(seen[-1]["timeline"]["boxes"]), 2)

        # 3. Native Target without expected_revision uses project_id directly
        self.tools.h3_continuity_identity_matrix(target=self.native_target)
        self.assertEqual(seen[-1]["project_id"], "p_rc1")

        # 4. Inline timeline dict + sequence name
        self.tools.h3_continuity_identity_matrix(
            name="custom_seq",
            timeline={"version": 1, "boxes": [{"id": "x1", "frames": 22}]},
            include_recommendations=False,
        )
        self.assertEqual(seen[-1]["name"], "custom_seq")
        self.assertIs(seen[-1]["include_recommendations"], False)

        # 5. Validation errors
        with self.assertRaises(StudioError) as err_missing:
            self.tools.h3_continuity_identity_matrix()
        self.assertEqual(err_missing.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as err_blank:
            self.tools.h3_continuity_identity_matrix(project_id="   ")
        self.assertEqual(err_blank.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as err_managed:
            self.tools.h3_continuity_identity_matrix(target=self.managed_target)
        self.assertEqual(err_managed.exception.code, "unsupported_target_operation")

        # 6. ToolAnnotations check via live server schema
        server = create_server(self.client)
        by_name = {t.name: t for t in anyio.run(server.list_tools)}
        ann = by_name["h3_continuity_identity_matrix"].annotations
        self.assertTrue(ann.read_only_hint)
        self.assertFalse(ann.destructive_hint)
        self.assertTrue(ann.idempotent_hint)
        self.assertFalse(ann.open_world_hint)

    def test_checkpoints_diff_and_cherry_pick(self) -> None:
        diff_reqs: list[dict] = []
        cp_reqs: list[dict] = []

        def handle_diff(req):
            body = json.loads(req["body"].decode("utf-8"))
            diff_reqs.append(body)
            return 200, {
                "ok": True,
                "project_id": "p_rc1",
                "checkpoint_id": "cp_1",
                "checkpoint": {"id": "cp_1", "name": "Draft 1", "created": "2026-12-30T00:00:00Z"},
                "diff": {"clips": [{"id": "b1", "changed": True}], "summary": {"changed_clips": 1}},
            }

        def handle_cherry_pick(req):
            body = json.loads(req["body"].decode("utf-8"))
            cp_reqs.append(body)
            return 200, {
                "ok": True,
                "project_id": "p_rc1",
                "checkpoint_id": "cp_1",
                "saved": bool(body.get("save", True)),
                "timeline": {"version": 1, "boxes": [{"id": "b1", "prompt": "Restored"}]},
                "revision": 5,
            }

        self.host.routes[("POST", "/h3c/projects/p_rc1/checkpoints/cp_1/diff")] = handle_diff
        self.host.routes[("POST", "/h3c/projects/p_rc1/checkpoints/cp_1/cherry-pick")] = handle_cherry_pick

        # 1. Diff minimal & with overrides
        d1 = self.tools.h3_checkpoints("diff", "p_rc1", checkpoint_id="cp_1")
        self.assertTrue(d1["ok"])
        self.assertEqual(diff_reqs[-1], {})

        d2 = self.tools.h3_checkpoints(
            "diff",
            "p_rc1",
            checkpoint_id="cp_1",
            current_timeline={"version": 1, "boxes": []},
            current_active_takes={"b1": "t2"},
            snapshot_active_takes={"b1": "t1"},
        )
        self.assertEqual(d2["diff"]["summary"]["changed_clips"], 1)
        self.assertEqual(diff_reqs[-1]["current_active_takes"], {"b1": "t2"})
        self.assertEqual(diff_reqs[-1]["snapshot_active_takes"], {"b1": "t1"})

        # 2. Cherry-pick with integer expected_revision & client_id
        selection = {"clips": ["b1"], "clip_modes": {"b1": "prompt"}, "story": False, "cast": [], "cast_style": False, "bridges": []}
        c1 = self.tools.h3_checkpoints(
            "cherry_pick",
            "p_rc1",
            checkpoint_id="cp_1",
            selection=selection,
            context_frames=22,
            save=True,
            expected_revision=4,
            client_id="mcp-agent-1",
        )
        self.assertTrue(c1["saved"])
        self.assertEqual(cp_reqs[-1]["selection"], selection)
        self.assertEqual(cp_reqs[-1]["context_frames"], 22)
        self.assertEqual(cp_reqs[-1]["expected_revision"], 4)
        self.assertEqual(cp_reqs[-1]["client_id"], "mcp-agent-1")

        # 3. Cherry-pick accepts native dict expected_revision (extracts project int) and save=False preview
        c2 = self.tools.h3_checkpoints(
            "cherry_pick",
            "p_rc1",
            checkpoint_id="cp_1",
            selection={"clips": ["b1"]},
            current_timeline={"version": 1, "boxes": []},
            save=False,
            expected_revision={"project": 9, "snapshot": 3},
        )
        self.assertFalse(c2["saved"])
        self.assertEqual(cp_reqs[-1]["expected_revision"], 9)
        self.assertEqual(cp_reqs[-1]["current_timeline"], {"version": 1, "boxes": []})

        # 4. Validation errors
        with self.assertRaises(StudioError) as err_no_cid:
            self.tools.h3_checkpoints("diff", "p_rc1")
        self.assertEqual(err_no_cid.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as err_no_sel:
            self.tools.h3_checkpoints("cherry_pick", "p_rc1", checkpoint_id="cp_1")
        self.assertEqual(err_no_sel.exception.code, "invalid_arguments")

    def test_plan_video_forwards_preflight_warnings_and_summary(self) -> None:
        warnings = [
            {
                "id": "pf-1",
                "severity": "warning",
                "code": "missing_cast_reference",
                "box_id": "b2",
                "message": "Clip 2 references cast member without pinned @image.",
            }
        ]
        summary = {"errors": 0, "warnings": 1, "auto_fixable": 1}
        self.host.routes[("POST", "/h3c/timeline/batch-plan")] = (
            200,
            {
                "ok": True,
                "outdated_items": [{"key": "box:b1", "kind": "box", "id": "b1", "number": 1, "label": "Clip 1", "reason": "Prompt changed", "deferred": False}],
                "steps": [
                    {"kind": "box", "id": "b1", "number": 1, "role": "outdated", "reason": "Prompt changed", "unfreeze_ending": True, "defer_full_video": True},
                    {"kind": "box", "id": "b2", "number": 2, "role": "unrendered", "reason": "", "unfreeze_ending": False, "defer_full_video": False},
                ],
                "affected_replacements": [],
                "skip_outdated_blocked": {"blocked": False, "blockers": []},
                "preflight_warnings": warnings,
                "preflight_summary": summary,
            },
        )
        self.host.routes[("POST", "/h3c/timeline/status")] = (200, self.context["native_status"])
        self.host.routes[("POST", "/h3c/timeline/prepare")] = (
            200,
            {"ok": True, "timeline": self.context["timeline"], "boxes": [], "fingerprint": "f" * 64},
        )

        planned = self.tools.h3_plan_video(
            self.native_target,
            self.native_rev,
            selection=VideoSelection(kind="all", include_outdated=True),
        )
        bp = planned["plan"]["batch_plan"]
        self.assertEqual(bp["preflight_warnings"], warnings)
        self.assertEqual(bp["preflight_summary"], summary)

    def test_export_interchange_supports_otio_zip_and_include_media(self) -> None:
        native_seen: list[dict] = []
        managed_seen: list[dict] = []

        self.host.routes[("POST", "/h3c/timeline/export/interchange")] = lambda req: (
            native_seen.append(json.loads(req["body"].decode("utf-8"))) or (200, {"ok": True, "format": native_seen[-1]["format"]})
        )
        self.host.routes[("POST", "/h3c/api/v1/projects/proj-rc1/export")] = lambda req: (
            managed_seen.append(json.loads(req["body"].decode("utf-8"))) or (200, {"api_version": 1, "kind": "interchange", "format": managed_seen[-1]["format"]})
        )

        for fmt in ("fcpxml", "edl", "otio", "zip"):
            res_n = self.tools.h3_export_interchange(
                self.native_target,
                self.native_rev,
                format=fmt,
                include_media=(fmt == "zip"),
            )
            self.assertEqual(res_n["format"], fmt)
            self.assertEqual(native_seen[-1]["format"], fmt)
            if fmt == "zip":
                self.assertIs(native_seen[-1]["include_media"], True)
            else:
                self.assertNotIn("include_media", native_seen[-1])

            res_m = self.tools.h3_export_interchange(
                self.managed_target,
                self.managed_rev,
                format=fmt,
                include_media=(fmt == "zip"),
            )
            self.assertEqual(res_m["format"], fmt)
            self.assertEqual(managed_seen[-1]["kind"], "interchange")
            self.assertEqual(managed_seen[-1]["format"], fmt)
            if fmt == "zip":
                self.assertIs(managed_seen[-1]["include_media"], True)


if __name__ == "__main__":
    unittest.main()
