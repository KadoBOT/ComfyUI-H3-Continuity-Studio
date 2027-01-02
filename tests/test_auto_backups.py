"""Offline unit tests for automatic project backups, SQLite kind migration, pruning, deduplication, and settings."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_stub_modules(root_dir: str):
    """Install lightweight stubs for ComfyUI-only imports when running outside ComfyUI."""
    if "folder_paths" not in sys.modules:
        fp = types.ModuleType("folder_paths")
        fp.get_system_user_directory = lambda name: os.path.join(root_dir, name)
        fp.get_output_directory = lambda: os.path.join(root_dir, "output")
        fp.get_input_directory = lambda: os.path.join(root_dir, "input")
        fp.get_temp_directory = lambda: os.path.join(root_dir, "temp")
        sys.modules["folder_paths"] = fp
    if "safetensors" not in sys.modules:
        st = types.ModuleType("safetensors")
        st.SafetensorError = RuntimeError
        st.safe_open = lambda *a, **kw: None
        sys.modules["safetensors"] = st
    import contextlib

    @contextlib.contextmanager
    def _noop_lock(_folder):
        yield

    if "h3_continuity.nodes" not in sys.modules:
        nodes_stub = types.ModuleType("h3_continuity.nodes")
        nodes_stub.sequences_root = lambda: os.path.join(root_dir, "sequences")
        nodes_stub.sequence_lock = _noop_lock
        sys.modules["h3_continuity.nodes"] = nodes_stub
    if "h3_continuity.store" not in sys.modules:
        store_stub = types.ModuleType("h3_continuity.store")
        store_stub.validate_name = lambda s: s.strip()
        store_stub.sequence_dir = lambda root, seq: os.path.join(root, seq)
        store_stub.empty_manifest = lambda seq: {"name": seq, "segments": [], "takes": []}
        store_stub.load_manifest = lambda folder: {"name": os.path.basename(folder), "segments": [], "takes": []}
        sys.modules["h3_continuity.store"] = store_stub
    if "h3_continuity.prompt_spec" not in sys.modules:
        ps_stub = types.ModuleType("h3_continuity.prompt_spec")
        ps_stub.sync_timeline_prompts = lambda tl, **kw: tl
        sys.modules["h3_continuity.prompt_spec"] = ps_stub
    if "h3_continuity.takes" not in sys.modules:
        takes_stub = types.ModuleType("h3_continuity.takes")
        sys.modules["h3_continuity.takes"] = takes_stub
    if "h3_continuity.project_archive" not in sys.modules:
        pa_stub = types.ModuleType("h3_continuity.project_archive")
        sys.modules["h3_continuity.project_archive"] = pa_stub


class AutoBackupsBackendTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.projects_dir = os.path.join(self.root, "h3c_projects")
        self.sequences_dir = os.path.join(self.root, "sequences")
        os.makedirs(self.projects_dir, exist_ok=True)
        os.makedirs(self.sequences_dir, exist_ok=True)
        _ensure_stub_modules(self.root)

        # Load studio_db directly and stub project_store's ComfyUI-dependent helpers cleanly.
        from h3_continuity import studio_db

        self.studio_db = studio_db
        self.db_file = os.path.join(self.projects_dir, studio_db.DB_FILENAME)
        studio_db._SCHEMA_READY.clear()
        studio_db._WAL_PATHS.clear()

    def tearDown(self):
        self.studio_db._SCHEMA_READY.clear()
        self.studio_db._WAL_PATHS.clear()
        self._tmp.cleanup()

    def test_existing_database_migrates_kind_column_to_manual(self):
        # Create a legacy database with project_checkpoints lacking the `kind` column.
        conn = sqlite3.connect(self.db_file)
        try:
            conn.executescript(
                """
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    sequence TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 0,
                    disk_sig TEXT NOT NULL DEFAULT '',
                    box_count INTEGER NOT NULL DEFAULT 0,
                    duration_s REAL NOT NULL DEFAULT 0.0,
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
                INSERT INTO projects (id, title, sequence, created, updated)
                VALUES ('proj_legacy', 'Legacy', 'seq_legacy', 100.0, 100.0);
                INSERT INTO project_checkpoints (id, project_id, name, sequence, timeline_json, active_takes_json, created)
                VALUES ('cp_old', 'proj_legacy', 'Old Cut', 'seq_legacy', '{"boxes":[]}', '{}', 101.0);
                """
            )
            conn.commit()
        finally:
            conn.close()

        # Opening via studio_db.connect triggers _ensure_schema additive migration.
        with self.studio_db.connect(self.db_file) as db:
            cols = {row["name"] for row in db.execute("PRAGMA table_info(project_checkpoints)").fetchall()}
            self.assertIn("kind", cols)
            row = db.execute("SELECT id, name, kind FROM project_checkpoints WHERE id = 'cp_old'").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["kind"], "manual")

    def _load_project_store_with_stubs(self):
        """Import project_store with lightweight store/nodes stubs if torch/av are absent."""
        import contextlib

        @contextlib.contextmanager
        def _noop_lock(_folder):
            yield

        nodes_stub = types.ModuleType("h3_continuity.nodes")
        nodes_stub.sequences_root = lambda: self.sequences_dir
        nodes_stub.sequence_lock = _noop_lock

        store_stub = types.ModuleType("h3_continuity.store")
        store_stub.validate_name = lambda s: s.strip()
        store_stub.sequence_dir = lambda root, seq: os.path.join(root, seq)
        store_stub.empty_manifest = lambda seq: {"name": seq, "segments": [], "takes": []}
        store_stub.load_manifest = lambda folder: {"name": os.path.basename(folder), "segments": [], "takes": []}

        # Inject stubs only if not already loaded.
        patched = {}
        for mod_name, mod_obj in (("h3_continuity.nodes", nodes_stub), ("h3_continuity.store", store_stub)):
            if mod_name not in sys.modules:
                sys.modules[mod_name] = mod_obj
                patched[mod_name] = None
        if "h3_continuity.prompt_spec" not in sys.modules:
            ps_stub = types.ModuleType("h3_continuity.prompt_spec")
            ps_stub.sync_timeline_prompts = lambda tl, **kw: tl
            sys.modules["h3_continuity.prompt_spec"] = ps_stub
            patched["h3_continuity.prompt_spec"] = None

        import importlib
        ps = importlib.import_module("h3_continuity.project_store")
        return ps, patched

    def test_backup_settings_persistence_and_validation(self):
        ps, _ = self._load_project_store_with_stubs()
        with mock.patch.object(ps, "projects_root", return_value=self.projects_dir):
            defaults = ps.load_backup_settings()
            self.assertEqual(defaults, {
                "enabled": True,
                "interval_minutes": 5,
                "max_auto_backups": 10,
                "pre_destructive_enabled": True,
            })

            updated = ps.save_backup_settings({
                "enabled": False,
                "interval_minutes": 2,
                "max_auto_backups": 20,
                "pre_destructive_enabled": False,
            })
            self.assertEqual(updated["enabled"], False)
            self.assertEqual(updated["interval_minutes"], 2)
            self.assertEqual(updated["max_auto_backups"], 20)
            self.assertEqual(updated["pre_destructive_enabled"], False)
            self.assertEqual(ps.load_backup_settings(), updated)

            with self.assertRaises(ValueError):
                ps.save_backup_settings({"interval_minutes": 0})
            with self.assertRaises(ValueError):
                ps.save_backup_settings({"max_auto_backups": True})
            with self.assertRaises(ValueError):
                ps.save_backup_settings({"enabled": "yes"})

    def test_save_checkpoint_kind_dedup_and_rolling_pruning_with_take_refs(self):
        ps, _ = self._load_project_store_with_stubs()
        with mock.patch.object(ps, "projects_root", return_value=self.projects_dir):
            ps.save_backup_settings({"max_auto_backups": 2})

            # Save 2 manual checkpoints (must never be pruned).
            m1 = ps.save_checkpoint(
                "proj_1", "Manual 1",
                timeline={"boxes": [{"id": "b1", "source_take": "t_m1"}]},
                sequence="seq_1",
                kind="manual",
            )
            m2 = ps.save_checkpoint(
                "proj_1", "Manual 2",
                timeline={"boxes": [{"id": "b1", "source_take": "t_m2"}]},
                sequence="seq_1",
                kind="manual",
            )
            self.assertEqual(m1["kind"], "manual")
            self.assertEqual(m2["kind"], "manual")

            # Duplicate auto backup matching latest checkpoint is skipped.
            dup = ps.save_checkpoint(
                "proj_1", "Auto dup",
                timeline={"boxes": [{"id": "b1", "source_take": "t_m2"}]},
                sequence="seq_1",
                kind="auto",
            )
            self.assertTrue(dup.get("skipped"))
            self.assertEqual(dup["id"], m2["id"])

            # Save 3 distinct auto backups -> only newest 2 survive, oldest pruned + take_refs cleaned.
            a1 = ps.save_checkpoint(
                "proj_1", "Auto 1",
                timeline={"boxes": [{"id": "b1", "source_take": "t_a1"}]},
                sequence="seq_1",
                kind="auto",
            )
            a2 = ps.save_checkpoint(
                "proj_1", "Auto 2",
                timeline={"boxes": [{"id": "b1", "source_take": "t_a2"}]},
                sequence="seq_1",
                kind="auto",
            )
            a3 = ps.save_checkpoint(
                "proj_1", "Auto 3",
                timeline={"boxes": [{"id": "b1", "source_take": "t_a3"}]},
                sequence="seq_1",
                kind="auto",
            )

            listed = ps.list_checkpoints("proj_1")
            by_id = {cp["id"]: cp for cp in listed}
            self.assertIn(m1["id"], by_id)
            self.assertIn(m2["id"], by_id)
            self.assertNotIn(a1["id"], by_id)
            self.assertIn(a2["id"], by_id)
            self.assertIn(a3["id"], by_id)
            self.assertEqual(by_id[a3["id"]]["kind"], "auto")

            # Verify project_take_refs for pruned auto checkpoint a1 were removed.
            with self.studio_db.connect(self.db_file) as db:
                a1_refs = db.execute(
                    "SELECT COUNT(*) AS cnt FROM project_take_refs WHERE owner_kind = 'checkpoint' AND owner_id = ?",
                    (a1["id"],),
                ).fetchone()["cnt"]
                a3_refs = db.execute(
                    "SELECT COUNT(*) AS cnt FROM project_take_refs WHERE owner_kind = 'checkpoint' AND owner_id = ?",
                    (a3["id"],),
                ).fetchone()["cnt"]
            self.assertEqual(a1_refs, 0)
            self.assertGreater(a3_refs, 0)

            # Save 12 pre_destructive checkpoints -> only newest 10 survive, manual & auto untouched.
            safety_ids = []
            for i in range(12):
                s = ps.save_checkpoint(
                    "proj_1", f"Safety {i}",
                    timeline={"boxes": [{"id": "b1", "source_take": f"t_s{i}"}]},
                    sequence="seq_1",
                    kind="pre_destructive",
                )
                self.assertEqual(s["kind"], "pre_destructive")
                safety_ids.append(s["id"])

            listed_after = ps.list_checkpoints("proj_1")
            safety_remaining = [cp["id"] for cp in listed_after if cp["kind"] == "pre_destructive"]
            manual_remaining = [cp["id"] for cp in listed_after if cp["kind"] == "manual"]
            auto_remaining = [cp["id"] for cp in listed_after if cp["kind"] == "auto"]
            self.assertEqual(len(safety_remaining), 10)
            self.assertNotIn(safety_ids[0], safety_remaining)
            self.assertNotIn(safety_ids[1], safety_remaining)
            self.assertEqual(len(manual_remaining), 2)
            self.assertEqual(len(auto_remaining), 2)

            # get_checkpoint also returns kind.
            fetched = ps.get_checkpoint("proj_1", safety_ids[-1])
            self.assertEqual(fetched["kind"], "pre_destructive")

            # Invalid kind rejected.
            with self.assertRaises(ValueError):
                ps.save_checkpoint("proj_1", "Bad", timeline={}, sequence="seq_1", kind="invalid")


if __name__ == "__main__":
    unittest.main()
