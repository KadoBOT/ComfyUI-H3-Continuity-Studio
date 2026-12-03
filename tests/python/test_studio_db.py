import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

if "COMFY_ROOT" not in os.environ:
    _portable_comfy = Path.home() / "ComfyUI" / "ComfyUI_windows_portable" / "ComfyUI"
    if (_portable_comfy / "main.py").is_file():
        os.environ["COMFY_ROOT"] = str(_portable_comfy)

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import studio_db  # noqa: E402


class StudioDbTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(mock.patch.stopall)
        mock.patch(
            "folder_paths.get_system_user_directory",
            side_effect=lambda name="system": str(self.root / name),
        ).start()

    def test_dynamic_db_path_isolation_and_windows_cleanup(self):
        first_path = studio_db.db_path()
        self.assertTrue(first_path.endswith("studio.sqlite3"))
        studio_db.setting_set("theme", {"mode": "dark"})
        self.assertEqual(studio_db.setting_get("theme"), {"mode": "dark"})

        # Switching folder_paths dynamically isolates to a brand new DB and cleans up cleanly on Windows.
        with tempfile.TemporaryDirectory() as other_dir:
            with mock.patch(
                "folder_paths.get_system_user_directory",
                side_effect=lambda name="system": os.path.join(other_dir, name),
            ):
                second_path = studio_db.db_path()
                self.assertNotEqual(os.path.realpath(first_path), os.path.realpath(second_path))
                self.assertIsNone(studio_db.setting_get("theme"))
                studio_db.setting_set("theme", {"mode": "slate"})
                self.assertEqual(studio_db.setting_get("theme"), {"mode": "slate"})
                with studio_db.connect() as db:
                    mode = db.execute("PRAGMA journal_mode").fetchone()[0]
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    fk = db.execute("PRAGMA foreign_keys").fetchone()[0]
                self.assertEqual(mode.lower(), "wal")
                self.assertEqual(version, 1)
                self.assertEqual(fk, 1)

        # Original DB is still untouched.
        self.assertEqual(studio_db.setting_get("theme"), {"mode": "dark"})

    def test_schema_contains_all_spec_tables(self):
        with studio_db.connect() as db:
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                ).fetchall()
            }
        expected = {
            "studio_meta",
            "kv_state",
            "agent_projects",
            "library_meta",
            "library_folders",
            "projects",
            "project_checkpoints",
            "project_take_refs",
            "studio_settings",
            "projects_fts",
        }
        self.assertTrue(expected.issubset(tables), f"Missing tables: {expected - tables}")

    def test_kv_write_read_conflict_deleted_and_list_kind(self):
        self.assertEqual(studio_db.kv_read("workflow", "g1", "workflow"), {"revision": 0, "value": None})
        r1 = studio_db.kv_write("workflow", "g1", "workflow", {"a": 1}, revision=0)
        self.assertEqual(r1, {"revision": 1, "value": {"a": 1}})
        self.assertEqual(studio_db.kv_read("workflow", "g1", "workflow"), {"revision": 1, "value": {"a": 1}})

        # Stale revision returns conflict without overwriting.
        conflict = studio_db.kv_write("workflow", "g1", "workflow", {"a": 2}, revision=0)
        self.assertTrue(conflict.get("conflict"))
        self.assertEqual(conflict["revision"], 1)
        self.assertEqual(conflict["value"], {"a": 1})

        # Library entries are listed by kind and readable by hash.
        studio_db.kv_write("library", "g1", "library", {"format": "h3-library", "graph": "g1"})
        studio_db.kv_write("library", "g2", "library", {"format": "h3-library", "graph": "g2"})
        listed = studio_db.kv_list_kind("library")
        self.assertEqual({row["graph"] for row in listed}, {"g1", "g2"})
        digest = studio_db.key_hash("library", "g1", "library")
        by_hash = studio_db.kv_read_by_hash(digest)
        self.assertIsNotNone(by_hash)
        self.assertEqual(by_hash["graph"], "g1")

        # Deleted tombstone blocks writes and hides workflow/job reads.
        self.assertFalse(studio_db.kv_deleted("g1"))
        studio_db.kv_write("deleted", "g1", "library", {"deleted": 123.0})
        self.assertTrue(studio_db.kv_deleted("g1"))
        self.assertEqual(studio_db.kv_read("workflow", "g1", "workflow"), {"revision": 0, "value": None})
        with self.assertRaisesRegex(ValueError, "permanently deleted"):
            studio_db.kv_write("workflow", "g1", "workflow", {"a": 3})

        # Deleting a key removes it cleanly.
        self.assertTrue(studio_db.kv_delete("library", "g2", "library"))
        self.assertFalse(studio_db.kv_delete("library", "g2", "library"))
        self.assertIsNone(studio_db.kv_read_by_hash(studio_db.key_hash("library", "g2", "library")))

    def test_non_destructive_legacy_h3c_state_and_agent_migration(self):
        state_dir = self.root / "h3c_state"
        state_dir.mkdir(parents=True, exist_ok=True)

        # 1) Legacy library entry
        lib_hash = studio_db.key_hash("library", "legacy-g1", "library")
        lib_file = state_dir / f"{lib_hash}.json"
        lib_payload = {
            "revision": 4,
            "value": {
                "format": "h3-library",
                "graph": "legacy-g1",
                "story": "1",
                "sequence": "Legacy-Seq",
                "updated": 1700000000.0,
                "workflow": {"id": "legacy-g1", "nodes": [], "links": []},
            },
        }
        lib_file.write_text(json.dumps(lib_payload), encoding="utf-8")

        # 2) Legacy workflow entries (two distinct graphs without explicit graph/node fields!)
        wf1_hash = studio_db.key_hash("workflow", "legacy-g1", "workflow")
        wf1_file = state_dir / f"{wf1_hash}.json"
        wf1_file.write_text(json.dumps({"revision": 7, "value": {"1/H3C_Story/state": "{}"}}), encoding="utf-8")

        wf2_hash = studio_db.key_hash("workflow", "legacy-g2", "workflow")
        wf2_file = state_dir / f"{wf2_hash}.json"
        wf2_file.write_text(json.dumps({"revision": 2, "value": {"2/H3C_Timeline/name": "Other"}}), encoding="utf-8")

        # 3) Legacy names entry
        names_hash = studio_db.key_hash("names", "library", "names")
        names_file = state_dir / f"{names_hash}.json"
        names_file.write_text(
            json.dumps({"revision": 3, "value": {"format": "h3-names", "names": {"old": "Renamed"}}}),
            encoding="utf-8",
        )

        # 4) Corrupt JSON file — must be skipped gracefully without aborting healthy files
        corrupt_hash = "f" * 64
        corrupt_file = state_dir / f"{corrupt_hash}.json"
        corrupt_file.write_text("{not valid json!!!", encoding="utf-8")

        # 5) Legacy agent project snapshot + corrupt agent file
        agent_dir = self.root / "h3c_agent" / "projects"
        agent_dir.mkdir(parents=True, exist_ok=True)
        agent_hash = hashlib.sha256("legacy-g1".encode()).hexdigest()
        agent_file = agent_dir / f"{agent_hash}.json"
        agent_payload = {
            "target": {"kind": "native", "graph": "legacy-g1", "timeline_node": "2"},
            "revision": 5,
            "workflow_ui": {"id": "legacy-g1", "nodes": [], "links": []},
        }
        agent_file.write_text(json.dumps(agent_payload), encoding="utf-8")
        bad_agent = agent_dir / ("e" * 64 + ".json")
        bad_agent.write_text("corrupt", encoding="utf-8")

        # Trigger migration explicitly and verify counts & idempotency.
        imported_state = studio_db.migrate_h3c_state_if_needed()
        self.assertEqual(imported_state, 4)
        self.assertEqual(studio_db.migrate_h3c_state_if_needed(), 0)

        imported_agent = studio_db.migrate_h3c_agent_if_needed()
        self.assertEqual(imported_agent, 1)
        self.assertEqual(studio_db.migrate_h3c_agent_if_needed(), 0)

        # All healthy migrated entries are readable via normal APIs.
        self.assertEqual(studio_db.kv_read("library", "legacy-g1", "library")["revision"], 4)
        self.assertEqual(studio_db.kv_read("workflow", "legacy-g1", "workflow")["revision"], 7)
        self.assertEqual(studio_db.kv_read("workflow", "legacy-g2", "workflow")["revision"], 2)
        self.assertEqual(
            studio_db.kv_read("names", "library", "names")["value"]["names"],
            {"old": "Renamed"},
        )
        self.assertEqual([r["key_hash"] for r in studio_db.kv_list_kind("library")], [lib_hash])
        self.assertEqual(studio_db.agent_read("legacy-g1")["revision"], 5)

        # Writing to a migrated legacy workflow row heals its kind/graph/node and bumps revision.
        updated = studio_db.kv_write("workflow", "legacy-g1", "workflow", {"1/H3C_Story/state": '{"title":"New"}'}, revision=7)
        self.assertEqual(updated["revision"], 8)

        # Original files must remain completely untouched on disk.
        self.assertTrue(lib_file.is_file())
        self.assertTrue(wf1_file.is_file())
        self.assertTrue(wf2_file.is_file())
        self.assertTrue(names_file.is_file())
        self.assertTrue(corrupt_file.is_file())
        self.assertTrue(agent_file.is_file())
        self.assertTrue(bad_agent.is_file())

    def test_library_meta_and_folders_lifecycle(self):
        studio_db.folder_create("  Album   Cuts ")
        studio_db.folder_create("Shorts")
        self.assertEqual(studio_db.folders_list(), ["Album Cuts", "Shorts"])

        meta = studio_db.meta_upsert(
            "p1",
            folder="Album Cuts",
            pinned=True,
            custom_title="My Custom Cut",
            content_hash="abc123",
        )
        self.assertTrue(meta["pinned"])
        self.assertFalse(meta["archived"])
        self.assertIsNone(meta["trashed_at"])
        self.assertEqual(meta["folder"], "Album Cuts")
        self.assertEqual(meta["custom_title"], "My Custom Cut")

        # Trash & restore preserve other fields.
        trashed = studio_db.meta_upsert("p1", trashed_at=1700000100.0)
        self.assertEqual(trashed["trashed_at"], 1700000100.0)
        self.assertEqual(trashed["folder"], "Album Cuts")
        restored = studio_db.meta_upsert("p1", trashed_at=None, archived=False)
        self.assertIsNone(restored["trashed_at"])
        self.assertTrue(restored["pinned"])

        # Rename folder updates member projects.
        studio_db.folder_rename("Album Cuts", "Albums")
        self.assertEqual(studio_db.folders_list(), ["Albums", "Shorts"])
        self.assertEqual(studio_db.meta_get("p1")["folder"], "Albums")

        # Deleting a folder clears folder='' on member projects and NEVER deletes projects.
        studio_db.folder_delete("Albums")
        self.assertEqual(studio_db.folders_list(), ["Shorts"])
        p1 = studio_db.meta_get("p1")
        self.assertIsNotNone(p1)
        self.assertEqual(p1["folder"], "")
        self.assertEqual(p1["custom_title"], "My Custom Cut")

    def test_fts_search_and_special_character_sanitization(self):
        studio_db.fts_upsert(
            "k1",
            title="Stellar Jett - Heavy Things Fall Up (v3)",
            sequence="audio-horizon-two-seconds-behind-v2",
            folder="Album",
            body="A neon observatory floating in rain.",
        )
        studio_db.fts_upsert(
            "k2",
            title="The Red Cup Stays Here",
            sequence="Project-1234",
            folder="Shorts",
            body="Morning coffee on a wooden porch.",
        )

        self.assertEqual(studio_db.fts_search("Stellar"), ["k1"])
        self.assertEqual(studio_db.fts_search("observatory"), ["k1"])
        self.assertEqual(studio_db.fts_search("audio-horizon"), ["k1"])
        self.assertEqual(studio_db.fts_search("porch"), ["k2"])

        # Special FTS5 characters and operators must never raise OperationalError.
        for tricky in (
            '"Stellar Jett - (v3): OR *"',
            "Stellar Jett - (v3)",
            "NOT * OR () : - + ^",
            "--- ***",
            '""',
            "   ",
        ):
            result = studio_db.fts_search(tricky)
            self.assertIsInstance(result, list)

        self.assertIn("k1", studio_db.fts_search("Stellar Jett - (v3)"))

        # Updating and deleting FTS rows works cleanly.
        studio_db.fts_upsert("k1", title="Renamed Observatory", sequence="seq1", folder="", body="")
        self.assertEqual(studio_db.fts_search("Renamed"), ["k1"])
        self.assertEqual(studio_db.fts_search("Stellar"), [])
        studio_db.fts_delete("k1")
        self.assertEqual(studio_db.fts_search("Renamed"), [])

    def test_concurrent_multithread_wal_reads_and_writes(self):
        errors = []
        barrier = threading.Barrier(12)

        def worker(idx):
            try:
                barrier.wait(timeout=5)
                for step in range(10):
                    studio_db.kv_write("workflow", f"graph-{idx}", "workflow", {"step": step})
                    rec = studio_db.kv_read("workflow", f"graph-{idx}", "workflow")
                    assert rec["value"]["step"] == step
                    studio_db.meta_upsert(f"proj-{idx}", pinned=(step % 2 == 0))
                    studio_db.fts_upsert(f"proj-{idx}", title=f"Project {idx} step {step}")
                    _ = studio_db.fts_search(f"Project {idx}")
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
            self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])


class SqliteBackedModulesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(mock.patch.stopall)
        mock.patch(
            "folder_paths.get_system_user_directory",
            side_effect=lambda name="system": str(self.root / name),
        ).start()
        mock.patch("folder_paths.get_user_directory", return_value=str(self.root / "user")).start()
        mock.patch("folder_paths.get_output_directory", return_value=str(self.root / "output")).start()
        mock.patch(
            "h3_continuity.nodes.sequences_root",
            return_value=str(self.root / "output" / "h3_sequences"),
        ).start()

    def _workflow(self, graph="g-sql", title="SQLite Story", sequence="SQLite-Seq", boxes=None):
        if boxes is None:
            boxes = [{"id": "b1", "frames": 22, "seed": 1, "prompt": "Rain over neon bridge"}]
        def node(nid, kind, fields):
            return {
                "id": nid,
                "type": kind,
                "inputs": [{"name": k, "widget": {"name": k}} for k in fields],
                "widgets_values": list(fields.values()),
            }
        fields_t = {
            "name": sequence,
            "timeline": json.dumps({"version": 1, "boxes": boxes}),
            "width": 768,
            "height": 448,
            "context_frames": 39,
            "carry_audio": True,
            "ref_image_size": "match",
            "audio_context_frames": 0,
        }
        ui = {
            "id": graph,
            "nodes": [
                node(1, "H3C_Story", {"state": json.dumps({"title": title, "timeline": "2"}), "idea": "Rain study"}),
                node(2, "H3C_Timeline", fields_t),
            ],
            "links": [],
        }
        api = {
            "1": {"class_type": "H3C_Story", "inputs": {"state": json.dumps({"title": title, "timeline": "2"}), "idea": "Rain study"}},
            "2": {"class_type": "H3C_Timeline", "inputs": dict(fields_t)},
            "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["2", 3]}},
        }
        return ui, api

    def test_saved_state_stores_in_sqlite_without_writing_json_files(self):
        from h3_continuity import saved_state

        # Pre-seed a legacy file before first DB open.
        legacy_path = Path(saved_state.path("workflow", "legacy-wf", "workflow"))
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.write_text(json.dumps({"revision": 3, "value": {"k": "legacy"}}), encoding="utf-8")

        # Reading legacy file works via SQLite auto-migration.
        self.assertEqual(saved_state.read("workflow", "legacy-wf", "workflow"), {"revision": 3, "value": {"k": "legacy"}})

        # Writing new state stores in studio.sqlite3, NOT a new h3c_state/*.json file.
        res = saved_state.write("workflow", "new-wf", "workflow", {"x": 42}, revision=0)
        self.assertEqual(res, {"revision": 1, "value": {"x": 42}})
        self.assertFalse(os.path.exists(saved_state.path("workflow", "new-wf", "workflow")))
        self.assertEqual(saved_state.read("workflow", "new-wf", "workflow"), {"revision": 1, "value": {"x": 42}})

        # Stale revision returns conflict: True.
        conflict = saved_state.write("workflow", "new-wf", "workflow", {"x": 99}, revision=0)
        self.assertTrue(conflict.get("conflict"))
        self.assertEqual(conflict["revision"], 1)

        # Corrupt pre-existing JSON file is set aside on write.
        corrupt_target = Path(saved_state.path("workflow", "corrupt-wf", "workflow"))
        corrupt_target.write_text("{broken json", encoding="utf-8")
        recovered = saved_state.write("workflow", "corrupt-wf", "workflow", {"ok": True})
        self.assertEqual(recovered["revision"], 1)
        self.assertIn("set_aside", recovered)
        self.assertTrue(os.path.isfile(recovered["set_aside"]))
        self.assertFalse(corrupt_target.exists())

    def test_story_library_syncs_meta_and_fts_on_save_and_delete(self):
        from h3_continuity import story_library

        ui, _ = self._workflow(graph="g-lib", title="Neon Observatory", sequence="Seq-Obs")
        saved = story_library.save("g-lib", "1", ui, "Seq-Obs")
        self.assertRegex(saved["id"], r"^[a-f0-9]{64}$")

        # library_meta and projects_fts are populated.
        meta = studio_db.meta_get(saved["id"])
        self.assertIsNotNone(meta)
        self.assertTrue(meta["content_hash"])
        self.assertIn(saved["id"], studio_db.fts_search("Observatory"))
        self.assertIn(saved["id"], studio_db.fts_search("neon bridge"))

        # listing and load work from SQLite without creating h3c_state/*.json.
        state_dir = self.root / "h3c_state"
        self.assertEqual(list(state_dir.glob("*.json")) if state_dir.exists() else [], [])
        rows = story_library.listing()
        self.assertEqual([r["id"] for r in rows], [saved["id"]])
        loaded = story_library.load(saved["id"])
        self.assertEqual(loaded["graph"], "g-lib")

        # Deleting removes library_meta, projects_fts, and kv_state entry.
        story_library.delete(saved["id"])
        self.assertIsNone(studio_db.meta_get(saved["id"]))
        self.assertEqual(studio_db.fts_search("Observatory"), [])
        self.assertEqual(story_library.listing(), [])

    def test_agent_projects_persist_in_sqlite(self):
        from h3_continuity.agent_api import projects

        ui, api = self._workflow(graph="g-agent", title="Agent Story", sequence="Seq-Agent")
        target = {"kind": "native", "graph": "g-agent", "timeline_node": "2", "story_node": "1"}
        registered = projects.register(target, ui, api)
        self.assertTrue(registered["execution_ready"])

        # Stored in SQLite agent_projects, not as h3c_agent/projects/*.json.
        agent_dir = self.root / "h3c_agent" / "projects"
        self.assertEqual(list(agent_dir.glob("*.json")) if agent_dir.exists() else [], [])
        self.assertTrue(bool(studio_db.agent_read("g-agent")))

        # Read, save, and list_projects work cleanly.
        doc = json.loads(registered["document_json"])
        doc["timeline"]["boxes"][0]["prompt"] = "Updated via SQLite"
        updated = projects.save(target, registered["revision"], doc)
        self.assertEqual(
            json.loads(updated["document_json"])["timeline"]["boxes"][0]["prompt"],
            "Updated via SQLite",
        )
        listed = projects.list_projects()["projects"]
        self.assertEqual([p["target"]["graph"] for p in listed], ["g-agent"])


if __name__ == "__main__":
    unittest.main()
