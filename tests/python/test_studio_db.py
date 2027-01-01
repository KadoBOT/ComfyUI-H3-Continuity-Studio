import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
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
        self.assertEqual(studio_db.folders_list(), ["Album Cuts", "General", "Shorts"])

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
        self.assertEqual(studio_db.folders_list(), ["Albums", "General", "Shorts"])
        self.assertEqual(studio_db.meta_get("p1")["folder"], "Albums")

        # Deleting a folder moves member projects to General and NEVER deletes projects.
        studio_db.folder_delete("Albums")
        self.assertEqual(studio_db.folders_list(), ["General", "Shorts"])
        p1 = studio_db.meta_get("p1")
        self.assertIsNotNone(p1)
        self.assertEqual(p1["folder"], "General")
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

    def test_mandatory_folders_migration_assigns_general_and_backfills_checkpoint_name(self):
        # Seed a raw pre-migration DB without projects.checkpoint_name, without General folder,
        # with one project having folder='', one with whitespace folder + existing FTS + corrupt
        # timeline_json (proving zero timeline_json reads on already-indexed rows), one with NO
        # library_meta row, and one already in 'Shorts'.
        db_file = studio_db.db_path()
        os.makedirs(os.path.dirname(db_file), exist_ok=True)
        raw = sqlite3.connect(db_file)
        try:
            raw.executescript(
                """
                CREATE TABLE studio_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE library_meta (
                    project_key TEXT PRIMARY KEY,
                    folder TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    archived INTEGER NOT NULL DEFAULT 0,
                    trashed_at REAL,
                    custom_title TEXT NOT NULL DEFAULT '',
                    origin TEXT NOT NULL DEFAULT 'studio',
                    content_hash TEXT NOT NULL DEFAULT '',
                    created REAL NOT NULL,
                    updated REAL NOT NULL
                );
                CREATE TABLE library_folders (name TEXT PRIMARY KEY, created REAL NOT NULL);
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    sequence TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    disk_sig TEXT NOT NULL DEFAULT '',
                    box_count INTEGER NOT NULL DEFAULT 0,
                    duration_s REAL NOT NULL DEFAULT 0.0,
                    timeline_json TEXT NOT NULL DEFAULT '{}',
                    story_settings_json TEXT NOT NULL DEFAULT '{}',
                    workflow_snapshot_json TEXT,
                    created REAL NOT NULL,
                    updated REAL NOT NULL
                );
                CREATE VIRTUAL TABLE projects_fts USING fts5(
                    project_key UNINDEXED,
                    title,
                    sequence,
                    folder,
                    body,
                    tokenize='unicode61 remove_diacritics 2'
                );
                INSERT INTO studio_meta (key, value) VALUES ('h3c_state_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('h3c_agent_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('h3c_projects_migrated_v1', '1');
                INSERT INTO library_folders (name, created) VALUES ('Shorts', 1700000000.0);

                INSERT INTO projects
                    (id, title, sequence, revision, disk_sig, box_count, duration_s,
                     timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
                VALUES
                    ('p-empty-folder', 'Pass One Film', 'seq_pass1', 1, 'sig1', 1, 1.0,
                     '{"boxes":[{"id":"b1","prompt":"Sunset bridge","frames":22}]}',
                     '{"legacy_checkpoint_name": "Pass 1"}', NULL, 1700000001.0, 1700000010.0),
                    ('p-no-meta', 'Orphan Film', 'seq_orphan', 1, 'sig2', 0, 0.0,
                     '{"boxes":[]}', '{}', NULL, 1700000002.0, 1700000011.0),
                    ('p-indexed-empty', 'Indexed Empty', 'seq_idx', 1, 'sig3', 1, 1.0,
                     '{corrupt-must-not-parse', '{}', NULL, 1700000003.0, 1700000012.0),
                    ('p-shorts', 'Shorts Film', 'seq_shorts', 1, 'sig4', 1, 1.0,
                     '{corrupt-untouched', '{}', NULL, 1700000004.0, 1700000013.0);

                INSERT INTO library_meta
                    (project_key, folder, pinned, archived, trashed_at, custom_title,
                     origin, content_hash, created, updated)
                VALUES
                    ('p-empty-folder', '', 0, 0, NULL, '', 'legacy', 'h1', 1700000001.0, 1700000010.0),
                    ('p-indexed-empty', '   ', 0, 0, NULL, '', 'studio', 'h3', 1700000003.0, 1700000012.0),
                    ('p-shorts', 'Shorts', 0, 0, NULL, '', 'studio', 'h4', 1700000004.0, 1700000013.0);

                INSERT INTO projects_fts (project_key, title, sequence, folder, body)
                VALUES
                    ('p-indexed-empty', 'Indexed Empty', 'seq_idx', '', 'preserved fts body'),
                    ('p-shorts', 'Shorts Film', 'seq_shorts', 'Shorts', 'untouched shorts body');
                """
            )
            raw.commit()
        finally:
            raw.close()

        studio_db._SCHEMA_READY.clear()
        studio_db._MIGRATED_PATHS.clear()

        with studio_db.connect() as db:
            cp_row = db.execute(
                "SELECT checkpoint_name FROM projects WHERE id = ?", ("p-empty-folder",)
            ).fetchone()
            no_meta_cp = db.execute(
                "SELECT checkpoint_name FROM projects WHERE id = ?", ("p-no-meta",)
            ).fetchone()
            idx_row = db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_projects_rev_updated'"
            ).fetchone()

        self.assertEqual(studio_db.DEFAULT_FOLDER, "General")
        self.assertIsNotNone(idx_row)
        self.assertEqual(cp_row["checkpoint_name"], "Pass 1")
        self.assertEqual(no_meta_cp["checkpoint_name"], "")
        self.assertIn("General", studio_db.folders_list())
        self.assertIn("Shorts", studio_db.folders_list())

        self.assertEqual(studio_db.meta_get("p-empty-folder")["folder"], "General")
        no_meta = studio_db.meta_get("p-no-meta")
        self.assertIsNotNone(no_meta)
        self.assertEqual(no_meta["folder"], "General")
        self.assertTrue(no_meta["content_hash"])
        self.assertEqual(studio_db.meta_get("p-indexed-empty")["folder"], "General")
        self.assertEqual(studio_db.meta_get("p-shorts")["folder"], "Shorts")

        general_hits = set(studio_db.fts_search("General"))
        self.assertTrue({"p-empty-folder", "p-no-meta", "p-indexed-empty"}.issubset(general_hits))
        self.assertNotIn("p-shorts", general_hits)
        self.assertIn("p-indexed-empty", studio_db.fts_search("preserved fts body"))
        self.assertIn("p-shorts", studio_db.fts_search("untouched shorts body"))
        self.assertEqual(studio_db.migrate_mandatory_folders_if_needed(), 0)

    def test_meta_upsert_rejects_empty_folder_and_defaults_to_general(self):
        meta = studio_db.meta_upsert("p1")
        self.assertEqual(meta["folder"], "General")
        self.assertIn("General", studio_db.folders_list())

        with self.assertRaises(ValueError):
            studio_db.meta_upsert("p1", folder="")
        with self.assertRaises(ValueError):
            studio_db.meta_upsert("p1", folder="   ")

        moved = studio_db.meta_upsert("p1", folder="Shorts")
        self.assertEqual(moved["folder"], "Shorts")
        kept = studio_db.meta_upsert("p1", pinned=True)
        self.assertEqual(kept["folder"], "Shorts")
        self.assertTrue(kept["pinned"])

    def test_general_folder_protected_from_rename_and_delete(self):
        with self.assertRaisesRegex(ValueError, "cannot be renamed"):
            studio_db.folder_rename("General", "Other")
        with self.assertRaisesRegex(ValueError, "cannot be renamed"):
            studio_db.folder_rename("  General  ", "Other")
        with self.assertRaisesRegex(ValueError, "cannot be deleted"):
            studio_db.folder_delete("General")
        with self.assertRaisesRegex(ValueError, "cannot be deleted"):
            studio_db.folder_delete("General", move_to="Other")
        self.assertIn("General", studio_db.folders_list())

    def test_folder_delete_moves_projects_to_target_or_general_and_updates_fts(self):
        studio_db.folder_create("Client A")
        studio_db.folder_create("Archive Box")
        studio_db.folder_create("Keep Folder")
        studio_db.meta_upsert("p1", folder="Client A")
        studio_db.fts_upsert(
            "p1",
            title="Neon Heist",
            sequence="seq_heist",
            folder="Client A",
            body="rooftop chase in rain",
        )
        studio_db.meta_upsert("p2", folder="Keep Folder")
        studio_db.fts_upsert(
            "p2",
            title="Quiet Garden",
            sequence="seq_garden",
            folder="Keep Folder",
            body="morning birds",
        )

        # Delete Client A -> move_to Archive Box updates meta + FTS atomically.
        dest = studio_db.folder_delete("Client A", move_to="Archive Box")
        self.assertEqual(dest, "Archive Box")
        self.assertNotIn("Client A", studio_db.folders_list())
        self.assertEqual(studio_db.meta_get("p1")["folder"], "Archive Box")
        self.assertIn("p1", studio_db.fts_search("Archive Box"))
        self.assertNotIn("p1", studio_db.fts_search("Client A"))
        self.assertIn("p1", studio_db.fts_search("rooftop chase"))
        self.assertEqual(studio_db.meta_get("p2")["folder"], "Keep Folder")

        # Delete Archive Box with default move_to=None -> moves to General and updates FTS.
        dest_default = studio_db.folder_delete("Archive Box")
        self.assertEqual(dest_default, "General")
        self.assertNotIn("Archive Box", studio_db.folders_list())
        self.assertEqual(studio_db.meta_get("p1")["folder"], "General")
        self.assertIn("p1", studio_db.fts_search("General"))
        self.assertNotIn("p1", studio_db.fts_search("Archive Box"))

        # Rename updates meta + FTS atomically and returns str.
        studio_db.meta_upsert("p1", folder="VendorX")
        renamed = studio_db.folder_rename("VendorX", "PartnerY")
        self.assertEqual(renamed, "PartnerY")
        self.assertEqual(studio_db.meta_get("p1")["folder"], "PartnerY")
        self.assertIn("p1", studio_db.fts_search("PartnerY"))
        self.assertEqual(studio_db.fts_search("VendorX"), [])

        # Deleting into self must be rejected.
        with self.assertRaises(ValueError):
            studio_db.folder_delete("Client B", move_to="Client B")

    def test_meta_upsert_many_batches_updates_and_returns_created_keys(self):
        studio_db.meta_upsert("p1", folder="Initial", pinned=True)
        studio_db.fts_upsert("p1", title="First", sequence="Seq1", folder="Initial", body="alpha")

        real_tx = studio_db.transaction
        tx_calls = 0

        def counting_tx(*args, **kw):
            nonlocal tx_calls
            tx_calls += 1
            return real_tx(*args, **kw)

        with mock.patch.object(studio_db, "transaction", side_effect=counting_tx):
            created = studio_db.meta_upsert_many(["p1", "p2", "p1"], folder="MovedBatch", archived=True)

        self.assertEqual(tx_calls, 1)
        self.assertEqual(created, {"p2"})
        self.assertIn("MovedBatch", studio_db.folders_list())
        m1 = studio_db.meta_get("p1")
        m2 = studio_db.meta_get("p2")
        self.assertEqual(m1["folder"], "MovedBatch")
        self.assertTrue(m1["pinned"])
        self.assertTrue(m1["archived"])
        self.assertEqual(m2["folder"], "MovedBatch")
        self.assertFalse(m2["pinned"])
        self.assertTrue(m2["archived"])
        self.assertIn("p1", studio_db.fts_search("MovedBatch"))
        self.assertEqual(studio_db.fts_search("Initial"), [])

    def test_query_plans_use_take_refs_fts_rowid_and_sequence_indexes(self):
        studio_db.fts_upsert("p-plan", title="Plan Film", sequence="Seq_Plan", folder="General", body="bridge")
        with studio_db.connect() as db:
            take_plan = [
                row["detail"]
                for row in db.execute(
                    "EXPLAIN QUERY PLAN DELETE FROM project_take_refs WHERE owner_kind = ? AND owner_id = ?",
                    ("project", "p-plan"),
                ).fetchall()
            ]
            self.assertTrue(
                any("idx_take_refs_owner" in line for line in take_plan),
                f"Expected idx_take_refs_owner in plan, got: {take_plan}",
            )

            fts_rowid = db.execute(
                "SELECT fts_rowid FROM projects_fts_map WHERE project_key = ?", ("p-plan",)
            ).fetchone()["fts_rowid"]
            fts_del_plan = [
                row["detail"]
                for row in db.execute(
                    "EXPLAIN QUERY PLAN DELETE FROM projects_fts WHERE rowid = ?",
                    (int(fts_rowid),),
                ).fetchall()
            ]
            self.assertTrue(
                any("INDEX 0:=" in line for line in fts_del_plan),
                f"Expected FTS rowid seek (INDEX 0:=) in plan, got: {fts_del_plan}",
            )

            fts_join_plan = [
                row["detail"]
                for row in db.execute(
                    """
                    EXPLAIN QUERY PLAN
                    SELECT m.project_key, m.fts_rowid, f.title, f.sequence, f.body
                    FROM projects_fts_map m
                    JOIN projects_fts f ON f.rowid = m.fts_rowid
                    WHERE m.project_key IN (?)
                    """,
                    ("p-plan",),
                ).fetchall()
            ]
            self.assertTrue(
                any("projects_fts_map" in line for line in fts_join_plan)
                and any("INDEX 0:=" in line for line in fts_join_plan),
                f"Expected projects_fts_map + FTS rowid seek in plan, got: {fts_join_plan}",
            )

            seq_plan = [
                row["detail"]
                for row in db.execute(
                    """
                    EXPLAIN QUERY PLAN
                    SELECT p.id, p.sequence, COALESCE(m.archived, 0) AS archived, p.updated
                    FROM projects p
                    LEFT JOIN library_meta m ON m.project_key = p.id
                    WHERE LOWER(TRIM(p.sequence)) = ?
                      AND p.revision > 0
                      AND m.trashed_at IS NULL
                    ORDER BY COALESCE(m.archived, 0) ASC, p.updated DESC, p.id ASC
                    """,
                    ("seq_plan",),
                ).fetchall()
            ]
            self.assertTrue(
                any("idx_projects_sequence_lower" in line for line in seq_plan),
                f"Expected idx_projects_sequence_lower in plan, got: {seq_plan}",
            )

    def test_legacy_db_backfills_projects_fts_map_and_keeps_user_version_1(self):
        target = studio_db.db_path()
        os.makedirs(os.path.dirname(target), exist_ok=True)
        raw = sqlite3.connect(target)
        try:
            raw.executescript(
                """
                CREATE TABLE studio_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE library_meta (
                    project_key TEXT PRIMARY KEY,
                    folder TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    archived INTEGER NOT NULL DEFAULT 0,
                    trashed_at REAL,
                    custom_title TEXT NOT NULL DEFAULT '',
                    origin TEXT NOT NULL DEFAULT 'studio',
                    content_hash TEXT NOT NULL DEFAULT '',
                    created REAL NOT NULL,
                    updated REAL NOT NULL
                );
                CREATE TABLE library_folders (name TEXT PRIMARY KEY, created REAL NOT NULL);
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    sequence TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    disk_sig TEXT NOT NULL DEFAULT '',
                    box_count INTEGER NOT NULL DEFAULT 0,
                    duration_s REAL NOT NULL DEFAULT 0.0,
                    checkpoint_name TEXT NOT NULL DEFAULT '',
                    timeline_json TEXT NOT NULL DEFAULT '{}',
                    story_settings_json TEXT NOT NULL DEFAULT '{}',
                    workflow_snapshot_json TEXT,
                    created REAL NOT NULL,
                    updated REAL NOT NULL
                );
                CREATE VIRTUAL TABLE projects_fts USING fts5(
                    project_key UNINDEXED,
                    title,
                    sequence,
                    folder,
                    body,
                    tokenize='unicode61 remove_diacritics 2'
                );
                INSERT INTO studio_meta (key, value) VALUES ('h3c_state_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('h3c_agent_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('h3c_projects_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('mandatory_folders_v1', '1');
                INSERT INTO library_folders (name, created) VALUES ('General', 1700000000.0);
                INSERT INTO library_folders (name, created) VALUES ('LegacyFolder', 1700000000.0);
                INSERT INTO library_meta
                    (project_key, folder, pinned, archived, trashed_at, custom_title,
                     origin, content_hash, created, updated)
                VALUES
                    ('legacy-1', 'LegacyFolder', 0, 0, NULL, '', 'studio', 'h1', 1700000001.0, 1700000001.0),
                    ('legacy-2', 'General', 0, 0, NULL, '', 'studio', 'h2', 1700000002.0, 1700000002.0);
                INSERT INTO projects_fts (project_key, title, sequence, folder, body)
                VALUES
                    ('legacy-1', 'Legacy One', 'seq_leg1', 'LegacyFolder', 'moonlit harbor'),
                    ('legacy-2', 'Legacy Two', 'seq_leg2', 'General', 'desert highway');
                PRAGMA user_version = 1;
                """
            )
            raw.commit()
        finally:
            raw.close()

        studio_db._SCHEMA_READY.clear()
        studio_db._MIGRATED_PATHS.clear()

        with studio_db.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            flag = db.execute(
                "SELECT value FROM studio_meta WHERE key = 'projects_fts_map_v1'"
            ).fetchone()
            mapped = {
                row["project_key"]: int(row["fts_rowid"])
                for row in db.execute("SELECT project_key, fts_rowid FROM projects_fts_map").fetchall()
            }
            actual = {
                row["project_key"]: int(row["rowid"])
                for row in db.execute("SELECT project_key, rowid FROM projects_fts").fetchall()
            }

        self.assertEqual(version, 1)
        self.assertIsNotNone(flag)
        self.assertEqual(flag["value"], "1")
        self.assertEqual(mapped, actual)
        self.assertEqual(set(mapped.keys()), {"legacy-1", "legacy-2"})

        # Folder rename updates FTS + map cleanly without leaving stale FTS rows.
        studio_db.folder_rename("LegacyFolder", "RenamedLegacy")
        self.assertEqual(studio_db.fts_search("RenamedLegacy"), ["legacy-1"])
        self.assertEqual(studio_db.fts_search("LegacyFolder"), [])
        self.assertEqual(studio_db.fts_search("moonlit harbor"), ["legacy-1"])

        # Upsert replaces old row via rowid and keeps map synchronized.
        studio_db.fts_upsert(
            "legacy-2",
            title="Legacy Two Revised",
            sequence="seq_leg2",
            folder="General",
            body="glacier ridge",
        )
        self.assertEqual(studio_db.fts_search("glacier ridge"), ["legacy-2"])
        self.assertEqual(studio_db.fts_search("desert highway"), [])

        # Deleting a missing key is a safe no-op; deleting an existing key removes both rows.
        studio_db.fts_delete("does-not-exist")
        studio_db.fts_delete("legacy-1")
        self.assertEqual(studio_db.fts_search("moonlit harbor"), [])
        with studio_db.connect() as db:
            fts_keys = [r["project_key"] for r in db.execute("SELECT project_key FROM projects_fts").fetchall()]
            map_keys = [r["project_key"] for r in db.execute("SELECT project_key FROM projects_fts_map").fetchall()]
        self.assertEqual(fts_keys, ["legacy-2"])
        self.assertEqual(map_keys, ["legacy-2"])

    def test_legacy_state_migration_defers_flag_on_lookup_and_glob_errors_then_recovers(self):
        state_dir = self.root / "h3c_state"
        state_dir.mkdir(parents=True, exist_ok=True)
        wf_hash = studio_db.key_hash("workflow", "transient-g1", "workflow")
        (state_dir / f"{wf_hash}.json").write_text(
            json.dumps({"revision": 3, "value": {"1/H3C_Story/state": "{}"}}),
            encoding="utf-8",
        )

        target = studio_db.db_path()
        real_path = studio_db._canonical_path(target)
        studio_db._SCHEMA_READY.discard(real_path)
        studio_db._MIGRATED_PATHS.discard(real_path)

        def _fail_state(name="system"):
            if name == "h3c_state":
                raise RuntimeError("h3c_state unavailable")
            return str(self.root / name)

        with mock.patch("folder_paths.get_system_user_directory", side_effect=_fail_state):
            self.assertEqual(studio_db.migrate_h3c_state_if_needed(target), 0)

        conn = studio_db._open_raw(target)
        try:
            flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_state_migrated_v1'"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(flag)

        with mock.patch.object(Path, "glob", side_effect=OSError("scandir failed")):
            self.assertEqual(studio_db.migrate_h3c_state_if_needed(target), 0)

        conn = studio_db._open_raw(target)
        try:
            flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_state_migrated_v1'"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(flag)

        # After recovery, migration imports the legacy record and sets the completion flag.
        self.assertEqual(studio_db.migrate_h3c_state_if_needed(target), 1)
        self.assertEqual(studio_db.migrate_h3c_state_if_needed(target), 0)
        self.assertEqual(studio_db.kv_read("workflow", "transient-g1", "workflow")["revision"], 3)
        conn = studio_db._open_raw(target)
        try:
            flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_state_migrated_v1'"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(flag)
        self.assertEqual(flag["value"], "1")

    def test_legacy_agent_migration_defers_flag_on_lookup_and_glob_errors_then_recovers(self):
        agent_dir = self.root / "h3c_agent" / "projects"
        agent_dir.mkdir(parents=True, exist_ok=True)
        agent_hash = hashlib.sha256("transient-agent".encode()).hexdigest()
        (agent_dir / f"{agent_hash}.json").write_text(
            json.dumps({"target": {"kind": "native", "graph": "transient-agent"}, "revision": 2}),
            encoding="utf-8",
        )

        target = studio_db.db_path()
        real_path = studio_db._canonical_path(target)
        studio_db._SCHEMA_READY.discard(real_path)
        studio_db._MIGRATED_PATHS.discard(real_path)

        def _fail_agent(name="system"):
            if name == "h3c_agent":
                raise RuntimeError("h3c_agent unavailable")
            return str(self.root / name)

        with mock.patch("folder_paths.get_system_user_directory", side_effect=_fail_agent):
            self.assertEqual(studio_db.migrate_h3c_agent_if_needed(target), 0)

        conn = studio_db._open_raw(target)
        try:
            flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_agent_migrated_v1'"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(flag)

        with mock.patch.object(Path, "glob", side_effect=OSError("glob failed")):
            self.assertEqual(studio_db.migrate_h3c_agent_if_needed(target), 0)

        conn = studio_db._open_raw(target)
        try:
            flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_agent_migrated_v1'"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(flag)

        self.assertEqual(studio_db.migrate_h3c_agent_if_needed(target), 1)
        self.assertEqual(studio_db.migrate_h3c_agent_if_needed(target), 0)
        self.assertEqual(studio_db.agent_read("transient-agent")["revision"], 2)
        conn = studio_db._open_raw(target)
        try:
            flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_agent_migrated_v1'"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(flag)
        self.assertEqual(flag["value"], "1")

    def test_ensure_initialized_distinguishes_folder_paths_error_from_non_default_path_and_retries(self):
        default_db = studio_db.db_path()
        real_default = studio_db._canonical_path(default_db)
        isolated_db = str(self.root / "isolated" / "studio.sqlite3")

        self.assertIs(studio_db._uses_folder_paths_root(default_db), True)
        self.assertIs(studio_db._uses_folder_paths_root(isolated_db), False)
        with mock.patch("folder_paths.get_system_user_directory", side_effect=RuntimeError("boom")):
            self.assertIsNone(studio_db._uses_folder_paths_root(default_db))

        state_dir = self.root / "h3c_state"
        state_dir.mkdir(parents=True, exist_ok=True)
        wf_hash = studio_db.key_hash("workflow", "deferred-init-g1", "workflow")
        (state_dir / f"{wf_hash}.json").write_text(
            json.dumps({"revision": 6, "value": {"1/H3C_Story/state": "{}"}}),
            encoding="utf-8",
        )

        studio_db._SCHEMA_READY.discard(real_default)
        studio_db._MIGRATED_PATHS.discard(real_default)

        from h3_continuity import project_store

        with (
            mock.patch("folder_paths.get_system_user_directory", side_effect=RuntimeError("projects root error")),
            mock.patch.object(project_store, "migrate_h3c_projects_if_needed") as mock_proj_migrate,
        ):
            studio_db._ensure_initialized(default_db, real_default)
            mock_proj_migrate.assert_not_called()

        self.assertNotIn(real_default, studio_db._MIGRATED_PATHS)
        self.assertFalse(
            studio_db._meta_flags_present(
                default_db,
                ("h3c_state_migrated_v1", "h3c_agent_migrated_v1", "h3c_projects_migrated_v1"),
            )
        )

        # Next call after folder_paths recovers completes migrations and caches real_default.
        studio_db._ensure_initialized(default_db, real_default)
        self.assertIn(real_default, studio_db._MIGRATED_PATHS)
        self.assertTrue(
            studio_db._meta_flags_present(
                default_db,
                ("h3c_state_migrated_v1", "h3c_agent_migrated_v1", "h3c_projects_migrated_v1"),
            )
        )
        self.assertEqual(studio_db.kv_read("workflow", "deferred-init-g1", "workflow")["revision"], 6)

    def test_ensure_initialized_omits_migrated_cache_when_state_migration_defers_then_retries(self):
        state_dir = self.root / "h3c_state"
        state_dir.mkdir(parents=True, exist_ok=True)
        wf_hash = studio_db.key_hash("workflow", "deferred-state-g1", "workflow")
        (state_dir / f"{wf_hash}.json").write_text(
            json.dumps({"revision": 9, "value": {"1/H3C_Story/state": "{}"}}),
            encoding="utf-8",
        )

        default_db = studio_db.db_path()
        real_default = studio_db._canonical_path(default_db)
        studio_db._SCHEMA_READY.discard(real_default)
        studio_db._MIGRATED_PATHS.discard(real_default)

        def _fail_state_only(name="system"):
            if name == "h3c_state":
                raise RuntimeError("h3c_state temporarily offline")
            return str(self.root / name)

        with mock.patch("folder_paths.get_system_user_directory", side_effect=_fail_state_only):
            with studio_db.connect(default_db):
                pass

        self.assertNotIn(real_default, studio_db._MIGRATED_PATHS)
        self.assertFalse(studio_db._meta_flags_present(default_db, ("h3c_state_migrated_v1",)))
        self.assertFalse(studio_db._meta_flags_present(default_db, ("h3c_projects_migrated_v1",)))

        # Next connection after h3c_state recovers completes all migrations and caches real_default.
        with studio_db.connect(default_db):
            pass
        self.assertIn(real_default, studio_db._MIGRATED_PATHS)
        self.assertTrue(
            studio_db._meta_flags_present(
                default_db,
                ("h3c_state_migrated_v1", "h3c_agent_migrated_v1", "h3c_projects_migrated_v1"),
            )
        )
        self.assertEqual(studio_db.kv_read("workflow", "deferred-state-g1", "workflow")["revision"], 9)

    def test_connect_reads_concurrently_without_blocking_on_active_transaction(self):
        studio_db.setting_set("concurrency_key", {"stage": "before"})

        writer_started = threading.Barrier(2)
        reader_finished = threading.Barrier(2)
        events: list[str] = []
        read_payload: list[dict] = []
        errors: list[BaseException] = []

        def writer():
            try:
                with studio_db.transaction() as db:
                    db.execute(
                        "UPDATE studio_settings SET value_json = ? WHERE key = ?",
                        (json.dumps({"stage": "after"}), "concurrency_key"),
                    )
                    events.append("writer_updated")
                    writer_started.wait(timeout=5)
                    # Hold the write transaction open until the concurrent reader finishes.
                    reader_finished.wait(timeout=5)
                    events.append("writer_committing")
            except BaseException as exc:
                errors.append(exc)

        def reader():
            try:
                writer_started.wait(timeout=5)
                with studio_db.connect() as db:
                    row = db.execute(
                        "SELECT value_json FROM studio_settings WHERE key = ?",
                        ("concurrency_key",),
                    ).fetchone()
                    read_payload.append(json.loads(row["value_json"]))
                events.append("reader_finished")
                reader_finished.wait(timeout=5)
            except BaseException as exc:
                errors.append(exc)

        t_writer = threading.Thread(target=writer)
        t_reader = threading.Thread(target=reader)
        t_writer.start()
        t_reader.start()
        t_writer.join(timeout=10)
        t_reader.join(timeout=10)

        self.assertFalse(t_writer.is_alive())
        self.assertFalse(t_reader.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(read_payload, [{"stage": "before"}])
        self.assertEqual(events, ["writer_updated", "reader_finished", "writer_committing"])
        self.assertEqual(studio_db.setting_get("concurrency_key"), {"stage": "after"})

    def test_connect_enforces_query_only_read_only_guardrail(self):
        studio_db.setting_set("guard_key", {"v": 1})

        with studio_db.connect() as db:
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute(
                    "INSERT INTO studio_settings (key, value_json, updated) VALUES (?, ?, ?)",
                    ("blocked_insert", "{}", 1.0),
                )
            with self.assertRaises(sqlite3.OperationalError):
                db.execute(
                    "UPDATE studio_settings SET value_json = ? WHERE key = ?",
                    ('{"v": 2}', "guard_key"),
                )

        self.assertEqual(studio_db.setting_get("guard_key"), {"v": 1})
        self.assertIsNone(studio_db.setting_get("blocked_insert"))

    def test_synchronous_normal_under_wal_and_full_fallback_when_wal_unavailable(self):
        with studio_db.connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 1)  # NORMAL
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        with studio_db.transaction() as db:
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 1)  # NORMAL

        # Simulate a filesystem or SQLite build that refuses WAL mode and stays in DELETE mode.
        fallback_db = str(self.root / "non_wal" / "studio.sqlite3")
        real_fallback = studio_db._canonical_path(fallback_db)
        studio_db._SCHEMA_READY.discard(real_fallback)
        studio_db._MIGRATED_PATHS.discard(real_fallback)
        studio_db._WAL_PATHS.discard(real_fallback)

        orig_open_raw = studio_db._open_raw

        class _NonWalCursor:
            def fetchone(self):
                return ("delete",)

        class _NonWalConnProxy:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, sql, *args):
                if sql.strip().upper() == "PRAGMA JOURNAL_MODE=WAL":
                    return _NonWalCursor()
                return self._inner.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        with mock.patch.object(
            studio_db,
            "_open_raw",
            side_effect=lambda target, **kw: _NonWalConnProxy(orig_open_raw(target, **kw)),
        ):
            studio_db._ensure_schema(fallback_db, real_fallback)

        self.assertNotIn(real_fallback, studio_db._WAL_PATHS)
        with studio_db.connect(fallback_db) as db:
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL
        with studio_db.transaction(fallback_db) as db:
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL

    def test_connect_multi_statement_snapshot_isolation_during_concurrent_commit(self):
        studio_db.setting_set("snap_a", {"v": 1})
        studio_db.setting_set("snap_b", {"v": 1})

        first_read_done = threading.Barrier(2)
        writer_committed = threading.Barrier(2)
        observed: list[tuple[dict, dict]] = []
        errors: list[BaseException] = []

        def reader():
            try:
                with studio_db.connect() as db:
                    self.assertTrue(db.in_transaction)
                    row_a = db.execute(
                        "SELECT value_json FROM studio_settings WHERE key = ?",
                        ("snap_a",),
                    ).fetchone()
                    first_read_done.wait(timeout=5)
                    # Wait for writer to commit both rows before executing the second SELECT.
                    writer_committed.wait(timeout=5)
                    row_b = db.execute(
                        "SELECT value_json FROM studio_settings WHERE key = ?",
                        ("snap_b",),
                    ).fetchone()
                    observed.append((json.loads(row_a["value_json"]), json.loads(row_b["value_json"])))
            except BaseException as exc:
                errors.append(exc)

        def writer():
            try:
                first_read_done.wait(timeout=5)
                with studio_db.transaction() as db:
                    db.execute(
                        "UPDATE studio_settings SET value_json = ? WHERE key = ?",
                        (json.dumps({"v": 2}), "snap_a"),
                    )
                    db.execute(
                        "UPDATE studio_settings SET value_json = ? WHERE key = ?",
                        (json.dumps({"v": 2}), "snap_b"),
                    )
                writer_committed.wait(timeout=5)
            except BaseException as exc:
                errors.append(exc)

        t_reader = threading.Thread(target=reader)
        t_writer = threading.Thread(target=writer)
        t_reader.start()
        t_writer.start()
        t_reader.join(timeout=10)
        t_writer.join(timeout=10)

        self.assertFalse(t_reader.is_alive())
        self.assertFalse(t_writer.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(observed, [({"v": 1}, {"v": 1})])
        self.assertEqual(studio_db.setting_get("snap_a"), {"v": 2})
        self.assertEqual(studio_db.setting_get("snap_b"), {"v": 2})

    def test_connect_serializes_with_lock_on_non_wal_fallback_database(self):
        fallback_db = str(self.root / "non_wal_lock" / "studio.sqlite3")
        real_fallback = studio_db._canonical_path(fallback_db)
        studio_db._SCHEMA_READY.discard(real_fallback)
        studio_db._MIGRATED_PATHS.discard(real_fallback)
        studio_db._WAL_PATHS.discard(real_fallback)

        orig_open_raw = studio_db._open_raw

        class _NonWalCursor:
            def fetchone(self):
                return ("delete",)

        class _NonWalConnProxy:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, sql, *args):
                if sql.strip().upper() == "PRAGMA JOURNAL_MODE=WAL":
                    return _NonWalCursor()
                return self._inner.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        with mock.patch.object(
            studio_db,
            "_open_raw",
            side_effect=lambda target, **kw: _NonWalConnProxy(orig_open_raw(target, **kw)),
        ):
            studio_db._ensure_initialized(fallback_db, real_fallback)

        self.assertNotIn(real_fallback, studio_db._WAL_PATHS)
        with studio_db.transaction(fallback_db) as db:
            db.execute(
                "INSERT INTO studio_settings (key, value_json, updated) VALUES (?, ?, ?)",
                ("non_wal_key", json.dumps({"stage": "before"}), 1.0),
            )

        writer_locked = threading.Event()
        reader_started = threading.Event()
        events: list[str] = []
        read_payload: list[dict] = []
        errors: list[BaseException] = []

        def writer():
            try:
                with studio_db.transaction(fallback_db) as db:
                    db.execute(
                        "UPDATE studio_settings SET value_json = ? WHERE key = ?",
                        (json.dumps({"stage": "after"}), "non_wal_key"),
                    )
                    events.append("writer_updated")
                    writer_locked.set()
                    reader_started.wait(timeout=5)
                    time.sleep(0.05)
                    events.append("writer_committing")
            except BaseException as exc:
                errors.append(exc)

        def reader():
            try:
                writer_locked.wait(timeout=5)
                reader_started.set()
                with studio_db.connect(fallback_db) as db:
                    row = db.execute(
                        "SELECT value_json FROM studio_settings WHERE key = ?",
                        ("non_wal_key",),
                    ).fetchone()
                    read_payload.append(json.loads(row["value_json"]))
                events.append("reader_finished")
            except BaseException as exc:
                errors.append(exc)

        t_writer = threading.Thread(target=writer)
        t_reader = threading.Thread(target=reader)
        t_writer.start()
        t_reader.start()
        t_writer.join(timeout=10)
        t_reader.join(timeout=10)

        self.assertFalse(t_writer.is_alive())
        self.assertFalse(t_reader.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(events, ["writer_updated", "writer_committing", "reader_finished"])
        self.assertEqual(read_payload, [{"stage": "after"}])

    def test_open_raw_closes_connection_when_pragma_raises(self):
        fake_conn = mock.MagicMock()

        def _fail_on_sync(sql, *args):
            if "SYNCHRONOUS" in sql.upper():
                raise sqlite3.OperationalError("simulated pragma error")
            return mock.MagicMock()

        fake_conn.execute.side_effect = _fail_on_sync

        with mock.patch("h3_continuity.studio_db.sqlite3.connect", return_value=fake_conn):
            with self.assertRaises(sqlite3.OperationalError):
                studio_db._open_raw(studio_db.db_path(), wal=True)

        fake_conn.close.assert_called_once()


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
        mock.patch("h3_continuity.takes.busy", return_value=False).start()

    def _workflow(self, project_id="proj-agent", sequence="Seq-Agent", boxes=None):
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
            "project_id": project_id,
            "width": 768,
            "height": 448,
            "context_frames": 39,
            "carry_audio": True,
            "ref_image_size": "match",
            "audio_context_frames": 0,
        }
        ui = {
            "id": project_id,
            "nodes": [node(2, "H3C_Timeline", fields_t)],
            "links": [],
        }
        api = {
            "2": {"class_type": "H3C_Timeline", "inputs": dict(fields_t)},
            "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["2", 3]}},
        }
        return ui, api

    def test_project_store_persists_in_sqlite_and_syncs_meta_fts_and_refs(self):
        from h3_continuity import project_store

        tl = {
            "version": 1,
            "story": {"title": "Neon Observatory", "premise": "A quiet rain study"},
            "boxes": [{"id": "b1", "frames": 22, "seed": 1, "prompt": "Rain over neon bridge", "source_take": "2026-12-01T10:00:00"}],
        }
        res = project_store.save_current(
            "proj-obs",
            title="Neon Observatory",
            sequence="Seq-Obs",
            timeline=tl,
        )
        self.assertEqual(res["revision"], 1)

        # Stored in studio.sqlite3 — no per-project current.json directory created.
        self.assertTrue(os.path.isfile(studio_db.db_path()))
        self.assertFalse((Path(project_store.projects_root()) / "proj-obs").exists())

        # library_meta, projects_fts, and project_take_refs are populated.
        meta = studio_db.meta_get("proj-obs")
        self.assertIsNotNone(meta)
        self.assertTrue(meta["content_hash"])
        self.assertIn("proj-obs", studio_db.fts_search("Observatory"))
        self.assertIn("proj-obs", studio_db.fts_search("neon bridge"))
        self.assertIn("2026-12-01T10:00:00", project_store.referenced_takes("Seq-Obs"))

        # Deleting removes projects row, library_meta, projects_fts, and take refs.
        project_store.delete_project("proj-obs")
        self.assertIsNone(project_store.load_current("proj-obs"))
        self.assertIsNone(studio_db.meta_get("proj-obs"))
        self.assertEqual(studio_db.fts_search("Observatory"), [])
        self.assertEqual(project_store.referenced_takes("Seq-Obs"), set())

    def test_story_backend_and_image_descriptions_use_studio_settings(self):
        from h3_continuity import image_descriptions, story_backend

        saved = story_backend.save_ai_settings({"model": "qwen3.5", "thinking": "low"})
        self.assertEqual(saved["model"], "qwen3.5")
        self.assertEqual(studio_db.setting_get("ai_settings")["model"], "qwen3.5")
        self.assertFalse((self.root / "h3c_projects" / "_ai_settings.json").exists())

        rec = image_descriptions.save("sha256:abc", "Tall man, dark coat.", image_descriptions.IDENTITY)
        self.assertEqual(rec["text"], "Tall man, dark coat.")
        self.assertEqual(image_descriptions.lookup("sha256:abc")["text"], "Tall man, dark coat.")
        self.assertIsInstance(studio_db.setting_get("image_descriptions"), dict)
        self.assertFalse((self.root / "h3c_projects" / "_image_descriptions.json").exists())

    def test_agent_projects_persist_in_sqlite_via_project_store(self):
        from h3_continuity.agent_api import projects

        ui, api = self._workflow(project_id="proj-agent", sequence="Seq-Agent")
        target = {"kind": "native", "project_id": "proj-agent", "timeline_node": "2"}
        registered = projects.register(target, ui, api)
        self.assertTrue(registered["execution_ready"])

        # Stored in SQLite studio.sqlite3, not legacy JSON files.
        self.assertFalse((self.root / "h3c_projects" / "proj-agent").exists())
        doc = json.loads(registered["document_json"])
        doc["timeline"]["boxes"][0]["prompt"] = "Updated via SQLite"
        updated = projects.save(target, registered["revision"], doc)
        self.assertEqual(
            json.loads(updated["document_json"])["timeline"]["boxes"][0]["prompt"],
            "Updated via SQLite",
        )
        listed = projects.list_projects()["projects"]
        self.assertEqual([p["target"]["project_id"] for p in listed], ["proj-agent"])

    def test_direct_v17_auto_migration_runs_on_first_db_access(self):
        from h3_continuity import image_descriptions, library_service, project_store
        from h3_continuity.agent_api import projects

        state_dir = self.root / "h3c_state"
        state_dir.mkdir(parents=True, exist_ok=True)
        agent_dir = self.root / "h3c_agent" / "projects"
        agent_dir.mkdir(parents=True, exist_ok=True)

        # 1) Legacy v1.7 h3-library story + workflow overlay + story_names + image-descriptions cache
        graph_lib = "v17-graph-1"
        tl_orig = {"version": 1, "boxes": [{"id": "b1", "frames": 22, "seed": 1, "prompt": "Old shot"}]}
        tl_overlaid = {"version": 1, "boxes": [{"id": "b1", "frames": 22, "seed": 1, "prompt": "Updated v17 shot"}]}
        wf_ui = {
            "id": graph_lib,
            "nodes": [
                {
                    "id": 1,
                    "type": "H3C_Story",
                    "inputs": [
                        {"name": "state", "widget": {"name": "state"}},
                        {"name": "idea", "widget": {"name": "idea"}},
                        {"name": "guide", "widget": {"name": "guide"}},
                        {"name": "template", "widget": {"name": "template"}},
                        {"name": "idea_images", "widget": {"name": "idea_images"}},
                    ],
                    "widgets_values": [
                        json.dumps({
                            "title": "Harbor  Rain",
                            "timeline": "2",
                            "sheet": "Wet cobblestones, amber streetlamps.",
                            "outline": [{"box": "b1", "beat": "Establishing harbor shot"}],
                        }),
                        "A quiet detective waits in harbor fog.",
                        "Keep 35mm grain.",
                        "noir-short",
                        json.dumps([{"filename": "ref1.png"}]),
                    ],
                },
                {
                    "id": 2,
                    "type": "H3C_Timeline",
                    "inputs": [
                        {"name": "name", "widget": {"name": "name"}},
                        {"name": "timeline", "widget": {"name": "timeline"}},
                    ],
                    "widgets_values": ["seq_v17_harbor", json.dumps(tl_orig)],
                },
            ],
            "links": [],
        }
        wf_api = {
            "2": {"class_type": "H3C_Timeline", "inputs": {"name": "seq_v17_harbor", "timeline": json.dumps(tl_orig)}},
            "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["2", 3]}},
        }

        lib_hash = studio_db.key_hash("library", graph_lib, "library")
        (state_dir / f"{lib_hash}.json").write_text(
            json.dumps({
                "revision": 3,
                "value": {
                    "format": "h3-library",
                    "graph": graph_lib,
                    "story": "1",
                    "sequence": "seq_v17_harbor",
                    "updated": 1730000000.0,
                    "workflow": wf_ui,
                },
            }),
            encoding="utf-8",
        )
        wf_hash = studio_db.key_hash("workflow", graph_lib, "workflow")
        (state_dir / f"{wf_hash}.json").write_text(
            json.dumps({"revision": 4, "value": {"2/H3C_Timeline/timeline": json.dumps(tl_overlaid)}}),
            encoding="utf-8",
        )
        names_hash = studio_db.key_hash("names", "library", "names")
        (state_dir / f"{names_hash}.json").write_text(
            json.dumps({"revision": 2, "value": {"format": "h3-names", "names": {"harbor rain": "Harbor Nocturne"}}}),
            encoding="utf-8",
        )
        desc_hash = studio_db.key_hash("workflow", "image-descriptions", "cache")
        (state_dir / f"{desc_hash}.json").write_text(
            json.dumps({
                "revision": 5,
                "value": {
                    "sha256:v17img:identity-traits-v1": {
                        "source": "sha256:v17img",
                        "text": "Silver hair, trench coat.",
                        "format": "identity-traits-v1",
                    }
                },
            }),
            encoding="utf-8",
        )

        # Matching agent_projects snapshot for graph_lib + standalone MCP native project
        agent_lib_hash = hashlib.sha256(graph_lib.encode()).hexdigest()
        (agent_dir / f"{agent_lib_hash}.json").write_text(
            json.dumps({
                "target": {"kind": "native", "graph": graph_lib, "timeline_node": "2", "story_node": "1"},
                "revision": 2,
                "workflow_ui": wf_ui,
                "workflow_api": wf_api,
            }),
            encoding="utf-8",
        )
        standalone_ui, standalone_api = self._workflow(project_id="mcp-standalone", sequence="Seq-MCP-V17")
        standalone_hash = hashlib.sha256("mcp-standalone".encode()).hexdigest()
        (agent_dir / f"{standalone_hash}.json").write_text(
            json.dumps({
                "target": {"kind": "native", "graph": "mcp-standalone", "timeline_node": "2"},
                "revision": 1,
                "workflow_ui": standalone_ui,
                "workflow_api": standalone_api,
            }),
            encoding="utf-8",
        )

        # Trigger ZERO manual migrations — first normal Studio DB access must migrate everything automatically!
        active = library_service.list_projects(view="active")["projects"]
        by_id = {p["id"]: p for p in active}
        self.assertIn(lib_hash, by_id)
        self.assertIn(standalone_hash, by_id)

        self.assertEqual(by_id[lib_hash]["display_title"], "Harbor Nocturne")
        self.assertEqual(by_id[standalone_hash]["origin"], "agent")

        loaded_lib = project_store.load_current(lib_hash)
        self.assertEqual(loaded_lib["title"], "Harbor Nocturne")
        self.assertEqual(loaded_lib["timeline"]["story"]["title"], "Harbor Nocturne")
        self.assertEqual(loaded_lib["timeline"]["story"]["premise"], "A quiet detective waits in harbor fog.")
        self.assertEqual(loaded_lib["timeline"]["story"]["rules"], "Keep 35mm grain.")
        self.assertEqual(loaded_lib["timeline"]["story"]["template"], "noir-short")
        self.assertEqual(loaded_lib["timeline"]["story"]["idea_images"], [{"filename": "ref1.png"}])
        self.assertEqual(loaded_lib["timeline"]["story"]["continuity_notes"], "Wet cobblestones, amber streetlamps.")
        self.assertEqual(loaded_lib["timeline"]["boxes"][0]["prompt"], "Updated v17 shot")
        self.assertEqual(loaded_lib["timeline"]["boxes"][0]["beat"], "Establishing harbor shot")

        # Image description cache migrated to studio_settings
        desc = image_descriptions.lookup("sha256:v17img")
        self.assertIsNotNone(desc)
        self.assertEqual(desc["text"], "Silver hair, trench coat.")

        # Both library+agent merged project and standalone agent project are execution_ready!
        view_lib = projects.read({"kind": "native", "project_id": lib_hash, "timeline_node": "2"})
        self.assertTrue(view_lib["execution_ready"])
        ctx_lib = projects.context({"kind": "native", "project_id": lib_hash, "timeline_node": "2"}, view_lib["revision"], "video")
        self.assertEqual(
            json.loads(ctx_lib["workflow"]["api"]["2"]["inputs"]["timeline"])["boxes"][0]["prompt"],
            "Updated v17 shot",
        )

        view_standalone = projects.read({"kind": "native", "project_id": standalone_hash, "timeline_node": "2"})
        self.assertTrue(view_standalone["execution_ready"])

        # Original v1.7 files remain untouched on disk
        self.assertTrue((state_dir / f"{lib_hash}.json").is_file())
        self.assertTrue((agent_dir / f"{standalone_hash}.json").is_file())

    def test_save_current_import_and_duplicate_preserve_mandatory_folder(self):
        from h3_continuity import project_store

        tl = {
            "version": 1,
            "story": {"title": "Short Cut"},
            "boxes": [{"id": "b1", "frames": 22, "seed": 1, "prompt": "Fast skyline pan"}],
        }
        project_store.save_current(
            "proj-shorts",
            title="Short Cut",
            sequence="Seq-Shorts",
            timeline=tl,
            story_settings={"legacy_checkpoint_name": "Cut 2"},
            folder="Shorts",
            _notify=False,
        )
        self.assertEqual(studio_db.meta_get("proj-shorts")["folder"], "Shorts")
        self.assertIn("Shorts", studio_db.folders_list())
        self.assertIn("proj-shorts", studio_db.fts_search("Shorts"))
        with studio_db.connect() as db:
            cp_name = db.execute(
                "SELECT checkpoint_name FROM projects WHERE id = ?", ("proj-shorts",)
            ).fetchone()["checkpoint_name"]
        self.assertEqual(cp_name, "Cut 2")

        # Subsequent save without folder preserves existing folder; save on new project defaults to General.
        project_store.save_current(
            "proj-shorts",
            title="Short Cut",
            sequence="Seq-Shorts",
            timeline=tl,
            _notify=False,
        )
        self.assertEqual(studio_db.meta_get("proj-shorts")["folder"], "Shorts")

        project_store.save_current(
            "proj-default",
            title="Default Cut",
            sequence="Seq-Default",
            timeline=tl,
            _notify=False,
        )
        self.assertEqual(studio_db.meta_get("proj-default")["folder"], "General")

        with self.assertRaises(ValueError):
            project_store.save_current(
                "proj-default",
                title="Default Cut",
                sequence="Seq-Default",
                timeline=tl,
                folder="",
                _notify=False,
            )

        # Duplicate preserves source project's folder.
        dup = project_store.duplicate_project("proj-shorts")
        self.assertEqual(studio_db.meta_get(dup["id"])["folder"], "Shorts")
        self.assertIn(dup["id"], studio_db.fts_search("Shorts"))

        # Import respects explicit folder, payload/metadata folder, and defaults to General.
        archive = project_store.export_json("proj-shorts")
        imp_explicit = project_store.import_json(archive, folder="Imported")
        self.assertEqual(studio_db.meta_get(imp_explicit["id"])["folder"], "Imported")
        self.assertIn(imp_explicit["id"], studio_db.fts_search("Imported"))

        imp_default = project_store.import_json(archive)
        self.assertEqual(studio_db.meta_get(imp_default["id"])["folder"], "General")
        self.assertIn(imp_default["id"], studio_db.fts_search("General"))

        imp_payload = project_store.import_json({**archive, "folder": "From Payload"})
        self.assertEqual(studio_db.meta_get(imp_payload["id"])["folder"], "From Payload")

        imp_meta = project_store.import_json(
            {**archive, "metadata": {**archive["metadata"], "folder": "From Metadata"}}
        )
        self.assertEqual(studio_db.meta_get(imp_meta["id"])["folder"], "From Metadata")

    def test_legacy_db_adds_and_backfills_project_checkpoints_box_count(self):
        target = studio_db.db_path()
        os.makedirs(os.path.dirname(target), exist_ok=True)
        raw = sqlite3.connect(target)
        try:
            raw.executescript(
                """
                CREATE TABLE studio_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    sequence TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    disk_sig TEXT NOT NULL DEFAULT '',
                    box_count INTEGER NOT NULL DEFAULT 0,
                    duration_s REAL NOT NULL DEFAULT 0.0,
                    checkpoint_name TEXT NOT NULL DEFAULT '',
                    timeline_json TEXT NOT NULL DEFAULT '{}',
                    story_settings_json TEXT NOT NULL DEFAULT '{}',
                    workflow_snapshot_json TEXT,
                    created REAL NOT NULL,
                    updated REAL NOT NULL
                );
                CREATE TABLE project_checkpoints (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    sequence TEXT NOT NULL,
                    timeline_json TEXT NOT NULL,
                    active_takes_json TEXT NOT NULL DEFAULT '{}',
                    created REAL NOT NULL
                );
                INSERT INTO studio_meta (key, value) VALUES ('h3c_state_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('h3c_agent_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('h3c_projects_migrated_v1', '1');
                INSERT INTO studio_meta (key, value) VALUES ('mandatory_folders_v1', '1');
                INSERT INTO projects (id, title, sequence, created, updated)
                VALUES ('proj_legacy', 'Legacy', 'seq_legacy', 1700000000.0, 1700000000.0);
                INSERT INTO project_checkpoints (id, project_id, name, sequence, timeline_json, active_takes_json, created)
                VALUES
                    ('cp_normal', 'proj_legacy', 'Normal', 'seq_legacy', '{"version":1,"boxes":[{"id":"b1"},{"id":"b2"},{"id":"b3"}]}', '{}', 1700000005.0),
                    ('cp_empty', 'proj_legacy', 'Empty', 'seq_legacy', '{"version":1,"boxes":[]}', '{}', 1700000004.0),
                    ('cp_nonlist', 'proj_legacy', 'NonList', 'seq_legacy', '{"version":1,"boxes":"not-a-list"}', '{}', 1700000003.0),
                    ('cp_nondict', 'proj_legacy', 'NonDict', 'seq_legacy', '["not-a-dict"]', '{}', 1700000002.0),
                    ('cp_malformed', 'proj_legacy', 'Malformed', 'seq_legacy', '{bad json', '{}', 1700000001.0);
                PRAGMA user_version = 1;
                """
            )
            raw.commit()
        finally:
            raw.close()

        studio_db._SCHEMA_READY.clear()
        studio_db._MIGRATED_PATHS.clear()

        with studio_db.connect() as db:
            cols = {row["name"] for row in db.execute("PRAGMA table_info(project_checkpoints)").fetchall()}
            self.assertIn("box_count", cols)
            flag = db.execute(
                "SELECT value FROM studio_meta WHERE key = 'project_checkpoints_box_count_v1'"
            ).fetchone()
            self.assertIsNotNone(flag)
            self.assertEqual(flag["value"], "1")
            counts = {
                row["id"]: row["box_count"]
                for row in db.execute("SELECT id, box_count FROM project_checkpoints").fetchall()
            }
            self.assertEqual(
                counts,
                {
                    "cp_normal": 3,
                    "cp_empty": 0,
                    "cp_nonlist": 0,
                    "cp_nondict": 0,
                    "cp_malformed": 0,
                },
            )
            plan = [
                row["detail"]
                for row in db.execute(
                    "EXPLAIN QUERY PLAN SELECT id, project_id, name, sequence, box_count, active_takes_json, created "
                    "FROM project_checkpoints WHERE project_id = ? ORDER BY created DESC, id DESC",
                    ("proj_legacy",),
                ).fetchall()
            ]
            self.assertTrue(
                any("COVERING INDEX idx_checkpoints_project_list" in detail for detail in plan),
                f"Expected covering index in query plan, got: {plan}",
            )

        # Guard key prevents backfill from re-running on subsequent opens.
        with studio_db.transaction() as db:
            db.execute("UPDATE project_checkpoints SET box_count = 99 WHERE id = 'cp_normal'")
        studio_db._SCHEMA_READY.clear()
        studio_db._MIGRATED_PATHS.clear()
        with studio_db.connect() as db:
            val = db.execute(
                "SELECT box_count FROM project_checkpoints WHERE id = 'cp_normal'"
            ).fetchone()["box_count"]
            self.assertEqual(val, 99)


if __name__ == "__main__":
    unittest.main()
