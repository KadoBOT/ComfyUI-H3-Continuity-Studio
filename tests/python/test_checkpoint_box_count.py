"""Host-runnable unit tests for project_checkpoints.box_count migration, writes, and list_checkpoints."""

from __future__ import annotations

from contextlib import contextmanager
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest import mock


def _ensure_bare_stubs() -> list[str]:
    """Install minimal stubs for ComfyUI-only modules when running outside ComfyUI."""
    installed: list[str] = []
    if "folder_paths" not in sys.modules:
        fp = types.ModuleType("folder_paths")
        fp.get_system_user_directory = lambda name="system": tempfile.gettempdir()
        fp.get_input_directory = lambda: tempfile.gettempdir()
        fp.get_output_directory = lambda: tempfile.gettempdir()
        fp.get_temp_directory = lambda: tempfile.gettempdir()
        fp.get_filename_list = lambda kind: []
        sys.modules["folder_paths"] = fp
        installed.append("folder_paths")

    for mod_name in ("torch", "numpy"):
        if mod_name not in sys.modules:
            sys.modules[mod_name] = types.ModuleType(mod_name)
            installed.append(mod_name)

    if "safetensors" not in sys.modules:
        st = types.ModuleType("safetensors")
        st.safe_open = lambda *a, **kw: None
        st.SafetensorError = RuntimeError
        sys.modules["safetensors"] = st
        installed.append("safetensors")

    if "safetensors.torch" not in sys.modules:
        st_torch = types.ModuleType("safetensors.torch")
        st_torch.save_file = lambda *a, **kw: None
        st_torch.load_file = lambda *a, **kw: {}
        sys.modules["safetensors.torch"] = st_torch
        installed.append("safetensors.torch")

    if "h3_continuity.takes" not in sys.modules:
        sys.modules["h3_continuity.takes"] = types.ModuleType("h3_continuity.takes")
        installed.append("h3_continuity.takes")

    if "h3_continuity.nodes" not in sys.modules:
        nodes_stub = types.ModuleType("h3_continuity.nodes")
        nodes_stub.sequences_root = lambda: tempfile.gettempdir()

        @contextmanager
        def _noop_lock(_folder):
            yield

        nodes_stub.sequence_lock = _noop_lock
        sys.modules["h3_continuity.nodes"] = nodes_stub
        installed.append("h3_continuity.nodes")

    return installed


class CheckpointBoxCountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._installed_stubs = _ensure_bare_stubs()
        cls.studio_db = importlib.import_module("h3_continuity.studio_db")
        cls.project_store = importlib.import_module("h3_continuity.project_store")

    @classmethod
    def tearDownClass(cls):
        for mod_name in getattr(cls, "_installed_stubs", []):
            sys.modules.pop(mod_name, None)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            self.project_store,
            "projects_root",
            return_value=os.path.join(self.temp.name, "h3c_projects"),
        ).start()
        mock.patch.object(
            self.project_store.nodes,
            "sequences_root",
            return_value=os.path.join(self.temp.name, "sequences"),
        ).start()
        self.studio_db._SCHEMA_READY.clear()
        self.studio_db._MIGRATED_PATHS.clear()

    def test_legacy_migration_adds_box_count_backfills_and_is_idempotent(self):
        target = self.studio_db.db_path()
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
                VALUES ('p_mig', 'Mig', 'seq_mig', 100.0, 100.0);
                INSERT INTO project_checkpoints (id, project_id, name, sequence, timeline_json, active_takes_json, created)
                VALUES
                    ('cp_ok', 'p_mig', 'Ok', 'seq_mig', '{"version":1,"boxes":[{"id":"a"},{"id":"b"}]}', '{}', 105.0),
                    ('cp_empty', 'p_mig', 'Empty', 'seq_mig', '{"version":1,"boxes":[]}', '{}', 104.0),
                    ('cp_nonlist', 'p_mig', 'NonList', 'seq_mig', '{"version":1,"boxes":123}', '{}', 103.0),
                    ('cp_bad', 'p_mig', 'Bad', 'seq_mig', '{broken', '{}', 102.0);
                PRAGMA user_version = 1;
                """
            )
            raw.commit()
        finally:
            raw.close()

        with self.studio_db.connect() as db:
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
                {"cp_ok": 2, "cp_empty": 0, "cp_nonlist": 0, "cp_bad": 0},
            )
            plan = [
                row["detail"]
                for row in db.execute(
                    "EXPLAIN QUERY PLAN SELECT id, project_id, name, kind, sequence, box_count, active_takes_json, created "
                    "FROM project_checkpoints WHERE project_id = ? ORDER BY created DESC, id DESC",
                    ("p_mig",),
                ).fetchall()
            ]
            self.assertTrue(
                any("COVERING INDEX idx_checkpoints_project_list" in d for d in plan),
                f"Expected covering index in query plan, got: {plan}",
            )

        # Second open must not overwrite box_count once the guard flag is set.
        with self.studio_db.transaction() as db:
            db.execute("UPDATE project_checkpoints SET box_count = 42 WHERE id = 'cp_ok'")
        self.studio_db._SCHEMA_READY.clear()
        self.studio_db._MIGRATED_PATHS.clear()
        with self.studio_db.connect() as db:
            self.assertEqual(
                db.execute("SELECT box_count FROM project_checkpoints WHERE id = 'cp_ok'").fetchone()["box_count"],
                42,
            )

    def test_save_and_list_checkpoints_never_selects_or_parses_timeline_json(self):
        pid = "proj_scalar"
        seq = "seq_scalar"
        tl_two = {"version": 1, "boxes": [{"id": "b1", "frames": 22}, {"id": "b2", "frames": 22}]}
        tl_empty = {"version": 1, "boxes": []}

        cp1 = self.project_store.save_checkpoint(pid, "Two Boxes", timeline=tl_two, sequence=seq)
        cp2 = self.project_store.save_checkpoint(pid, "Empty", timeline=tl_empty, sequence=seq)

        with self.studio_db.transaction() as db:
            db.execute(
                """
                INSERT INTO project_checkpoints
                    (id, project_id, name, sequence, box_count, timeline_json, active_takes_json, created)
                VALUES
                    ('cp_bad', ?, 'Malformed', ?, 0, '{corrupt', '{bad', 1.0),
                    ('cp_div', ?, 'Divergent', ?, 5, '{"version":1,"boxes":[]}', 'null', 2.0)
                """,
                (pid, seq, pid, seq),
            )

        traced_sql: list[str] = []
        loads_calls: list[str] = []
        real_connect = self.studio_db.connect
        real_loads = self.project_store.json.loads

        @contextmanager
        def _tracing_connect(*args, **kwargs):
            with real_connect(*args, **kwargs) as conn:
                conn.set_trace_callback(traced_sql.append)
                try:
                    yield conn
                finally:
                    conn.set_trace_callback(None)

        def _spy_loads(s, *args, **kwargs):
            loads_calls.append(s)
            return real_loads(s, *args, **kwargs)

        with (
            mock.patch.object(self.studio_db, "connect", side_effect=_tracing_connect),
            mock.patch.object(self.project_store.json, "loads", side_effect=_spy_loads),
        ):
            listed = self.project_store.list_checkpoints(pid)

        self.assertEqual(len(listed), 4)
        self.assertTrue(traced_sql)
        for sql in traced_sql:
            self.assertNotIn("timeline_json", sql.lower())
        for payload in loads_calls:
            self.assertNotIn("corrupt", str(payload))
            self.assertNotIn('"boxes"', str(payload))

        by_id = {row["id"]: row for row in listed}
        self.assertEqual(
            set(by_id[cp1["id"]].keys()),
            {"id", "project_id", "name", "kind", "created", "sequence", "active_takes", "boxes"},
        )
        self.assertEqual(by_id[cp1["id"]]["boxes"], 2)
        self.assertEqual(by_id[cp2["id"]]["boxes"], 0)
        self.assertEqual(by_id["cp_div"]["boxes"], 5)
        self.assertIsNone(by_id["cp_div"]["active_takes"])
        self.assertEqual(by_id["cp_bad"]["boxes"], 0)
        self.assertEqual(by_id["cp_bad"]["active_takes"], {})
        self.assertEqual([r["id"] for r in listed[-2:]], ["cp_div", "cp_bad"])

        # get_checkpoint still returns the full timeline payload.
        full = self.project_store.get_checkpoint(pid, cp1["id"])
        self.assertEqual(len(full["timeline"]["boxes"]), 2)


if __name__ == "__main__":
    unittest.main()
