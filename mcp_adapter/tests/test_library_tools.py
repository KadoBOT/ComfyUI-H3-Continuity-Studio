"""MCP adapter unit tests for fast Library search, folder delete move_to, and native save/import folder params."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from h3c_mcp.tools import StudioTools, Target
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


class LibraryAndFolderToolsTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = StudioClient(self.host.url, roots=[self.root])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, self.root)
        self.native_target = Target(kind="native", project_id="p1", timeline_node="2")
        self.managed_target = Target(kind="managed", id="m1")
        self.native_rev = {"project": 1, "snapshot": 1}

    def route(self, method, path, result=None):
        self.host.routes[(method, path)] = (200, result if result is not None else {"ok": True})

    def test_library_search_include_projects_false_encodes_zero(self):
        self.route(
            "GET",
            "/h3c/library/projects?q=&view=active&folder=&sort=updated&dir=desc&include_projects=0",
            {
                "ok": True,
                "projects": [],
                "folders": [{"name": "General", "count": 2, "total": 2}],
                "counts": {"active": 2},
                "default_folder": "General",
            },
        )
        res = self.tools.h3_library_search(include_projects=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["projects"], [])
        self.assertEqual(res["default_folder"], "General")

    def test_library_folders_delete_sends_move_to(self):
        self.route(
            "POST",
            "/h3c/library/folders",
            {"ok": True, "moved_to": "Target", "folders": [{"name": "General", "count": 0}, {"name": "Target", "count": 2}]},
        )
        res = self.tools.h3_library_folders(action="delete", name="Old", move_to="Target")
        self.assertTrue(res["ok"])
        posted = json.loads(self.host.requests[-1]["body"])
        self.assertEqual(posted["action"], "delete")
        self.assertEqual(posted["name"], "Old")
        self.assertEqual(posted["move_to"], "Target")

    def test_library_update_meta_and_move_reject_empty_folder(self):
        with self.assertRaises(StudioError) as err_meta:
            self.tools.h3_library_update_meta("p1", folder="")
        self.assertEqual(err_meta.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as err_move:
            self.tools.h3_library_lifecycle("move", ["p1"], folder="   ")
        self.assertEqual(err_move.exception.code, "invalid_arguments")

    def test_save_project_forwards_folder_on_native_and_rejects_managed(self):
        self.route(
            "POST",
            "/h3c/agent/projects/save",
            {"target": self.native_target.wire(), "revision": {"project": 2, "snapshot": 1}, "document_json": "{}"},
        )
        doc_json = json.dumps({"title": "Demo", "sequence": "Seq1", "timeline": {"version": 1, "boxes": []}})
        res = self.tools.h3_save_project(
            self.native_target,
            self.native_rev,
            doc_json,
            folder="Client A",
        )
        self.assertEqual(res["revision"]["project"], 2)
        posted = json.loads(self.host.requests[-1]["body"])
        self.assertEqual(posted["folder"], "Client A")

        with self.assertRaises(StudioError) as err_empty:
            self.tools.h3_save_project(self.native_target, self.native_rev, doc_json, folder="")
        self.assertEqual(err_empty.exception.code, "invalid_arguments")

        with self.assertRaises(StudioError) as err_managed:
            self.tools.h3_save_project(self.managed_target, {"project": 1}, doc_json, folder="Client A")
        self.assertEqual(err_managed.exception.code, "unsupported_target_operation")

    def test_project_import_json_forwards_folder(self):
        self.route("POST", "/h3c/projects/import", {"project": {"id": "p9", "title": "Imp"}})
        archive = json.dumps({"format": "h3c-project-json", "timeline": {"version": 1, "boxes": []}})
        res = self.tools.h3_project_import_json(archive, folder="Client A")
        self.assertEqual(res["target"], {"kind": "native", "project_id": "p9", "timeline_node": "1"})
        posted = json.loads(self.host.requests[-1]["body"])
        self.assertEqual(posted["folder"], "Client A")

        with self.assertRaises(StudioError) as err_empty:
            self.tools.h3_project_import_json(archive, folder="  ")
        self.assertEqual(err_empty.exception.code, "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
