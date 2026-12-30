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

    def test_library_search_compute_total_encodes_flag(self):
        self.route(
            "GET",
            "/h3c/library/projects?q=&view=active&folder=&sort=updated&dir=desc&include_projects=0&compute_total=1",
            {
                "ok": True,
                "projects": [],
                "folders": [{"name": "General", "count": 2, "total": 2}],
                "counts": {"active": 2, "all": 2},
                "default_folder": "General",
                "total_disk_bytes": 8192,
            },
        )
        res = self.tools.h3_library_search(include_projects=False, compute_total=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["projects"], [])
        self.assertEqual(res["total_disk_bytes"], 8192)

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

    def test_library_search_sort_size_returns_disk_usage_fields(self):
        self.route(
            "GET",
            "/h3c/library/projects?q=&view=active&folder=&sort=size&dir=desc&include_projects=1",
            {
                "ok": True,
                "projects": [
                    {"id": "p2", "title": "Big", "disk_bytes": 4096},
                    {"id": "p1", "title": "Small", "disk_bytes": 1024},
                ],
                "folders": [{"name": "General", "count": 2, "total": 2}],
                "counts": {"active": 2},
                "default_folder": "General",
                "total_disk_bytes": 5120,
            },
        )
        res = self.tools.h3_library_search(sort="size", direction="desc")
        self.assertTrue(res["ok"])
        self.assertEqual(res["total_disk_bytes"], 5120)
        self.assertEqual([p["id"] for p in res["projects"]], ["p2", "p1"])

    def test_takes_delete_unused_dry_run_and_apply(self):
        self.route(
            "POST",
            "/h3c/agent/projects/context",
            {
                "name": "seq1",
                "project_id": "p1",
                "timeline": {"version": 1, "boxes": []},
                "settings": {},
                "story_settings": {},
                "workflow": {"ui": {"nodes": []}, "api": {}},
                "prompt": {},
                "outputs": [],
                "fields": {},
                "timeline_node": "2",
            },
        )
        self.route(
            "POST",
            "/h3c/timeline/takes/delete",
            {"ok": True, "count": 2, "bytes": 8192, "protected_by_checkpoints": 1},
        )
        preview = self.tools.h3_takes_delete(self.native_target, self.native_rev, scope="unused", dry_run=True)
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["count"], 2)
        posted_preview = json.loads(self.host.requests[-1]["body"])
        self.assertEqual(posted_preview["scope"], "unused")
        self.assertIs(posted_preview["apply"], False)

        applied = self.tools.h3_takes_delete(self.native_target, self.native_rev, scope="unused", dry_run=False)
        self.assertTrue(applied["ok"])
        posted_apply = json.loads(self.host.requests[-1]["body"])
        self.assertEqual(posted_apply["scope"], "unused")
        self.assertIs(posted_apply["apply"], True)

    def test_project_export_and_import_archive(self):
        fake_zip = b"PK\x03\x04fake-archive-bytes"
        self.host.routes[("GET", "/h3c/projects/p1/export-archive?include_archived_takes=1")] = (
            200,
            fake_zip,
            {"Content-Type": "application/zip"},
        )
        out_path = self.root / "backup.h3c-archive.zip"
        exported = self.tools.h3_project_export_archive(
            "p1",
            str(out_path),
            include_archived_takes=True,
        )
        self.assertEqual(exported["project_id"], "p1")
        self.assertTrue(exported["include_archived_takes"])
        self.assertEqual(exported["size"], len(fake_zip))
        self.assertEqual(out_path.read_bytes(), fake_zip)

        self.route(
            "POST",
            "/h3c/projects/import-archive",
            {
                "project": {"id": "p-restored", "title": "Restored", "sequence": "seq_import_1"},
                "summary": {"sequence": "seq_import_1", "sequence_files": 2, "assets": 1},
            },
        )
        imported = self.tools.h3_project_import_archive(
            str(out_path),
            timeline_node="2",
            folder="Client A",
        )
        self.assertEqual(
            imported["target"],
            {"kind": "native", "project_id": "p-restored", "timeline_node": "2"},
        )
        self.assertEqual(imported["summary"]["assets"], 1)
        last_req = self.host.requests[-1]
        self.assertEqual(last_req["method"], "POST")
        self.assertEqual(last_req["path"], "/h3c/projects/import-archive")
        self.assertIn(b"Client A", last_req["body"])
        self.assertIn(fake_zip, last_req["body"])

        with self.assertRaises(StudioError) as err_empty:
            self.tools.h3_project_import_archive(str(out_path), folder="   ")
        self.assertEqual(err_empty.exception.code, "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
