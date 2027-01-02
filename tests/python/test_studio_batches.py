import asyncio
import copy
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tests.continuity_support import enable_comfy_cpu

if "COMFY_ROOT" not in os.environ:
    _portable_comfy = Path.home() / "ComfyUI" / "ComfyUI_windows_portable" / "ComfyUI"
    if (_portable_comfy / "main.py").is_file():
        os.environ["COMFY_ROOT"] = str(_portable_comfy)

enable_comfy_cpu()

from h3_continuity import project_store, routes, store, story_vram, studio_batches, studio_db, takes, timeline  # noqa: E402


def _sample_record(
    *,
    sequence: str = "seq_a",
    project_id: str = "",
    state: str = "queued",
    mode: str = "steps",
    request_key: str | None = None,
    request_digest: str | None = None,
    steps: list[dict] | None = None,
    graph: dict | None = None,
    base_timeline: dict | None = None,
    title: str = "Test batch",
) -> dict:
    if steps is None:
        steps = [
            {
                "index": 0,
                "kind": "box",
                "id": "b1",
                "number": 1,
                "label": "Clip 1",
                "state": "pending",
                "prompt_id": None,
                "error": None,
            }
        ]
    if graph is None:
        graph = {"prompt": {"1": {"class_type": "H3C_Timeline", "inputs": {}}}, "outputs": ["2"], "workflow": {"nodes": []}}
    if base_timeline is None:
        base_timeline = {"prompt": "base", "boxes": [{"id": "b1", "frames": 73, "prompt": "p1", "seed": 1}]}
    return {
        "sequence": sequence,
        "project_id": project_id,
        "title": title,
        "state": state,
        "mode": mode,
        "timeline_node": "1",
        "context_frames": 39,
        "total_steps": len(steps),
        "request_key": request_key,
        "request_digest": request_digest,
        "steps": steps,
        "graph": graph,
        "base_timeline": base_timeline,
    }


class StudioBatchesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(mock.patch.stopall)
        mock.patch(
            "folder_paths.get_system_user_directory",
            side_effect=lambda name="system": str(self.root / name),
        ).start()
        mock.patch(
            "h3_continuity.nodes.sequences_root",
            return_value=str(self.root / "output" / "h3_sequences"),
        ).start()
        mock.patch("h3_continuity.takes._queue", return_value=([], [])).start()

    def test_schema_creates_studio_batches_on_existing_db(self):
        # Create a pre-existing DB without studio_batches and with a projects row.
        target = studio_db.db_path()
        os.makedirs(os.path.dirname(target), exist_ok=True)
        conn = sqlite3.connect(target)
        try:
            conn.executescript(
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
                INSERT INTO projects (id, title, sequence, revision, created, updated)
                VALUES ('existing-1', 'Existing', 'seq_old', 1, 1.0, 1.0);
                """
            )
            conn.commit()
        finally:
            conn.close()

        with studio_db.connect() as db:
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            indexes = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ).fetchall()
            }
            existing_title = db.execute(
                "SELECT title FROM projects WHERE id = 'existing-1'"
            ).fetchone()[0]

        self.assertIn("studio_batches", tables)
        self.assertIn("idx_studio_batches_state", indexes)
        self.assertIn("idx_studio_batches_sequence", indexes)
        self.assertIn("idx_studio_batches_request_key", indexes)
        self.assertIn("idx_studio_batches_active_prompts", indexes)
        self.assertEqual(existing_title, "Existing")

    def test_request_key_idempotent_replay_and_conflict(self):
        first, created = studio_batches.insert_batch(
            _sample_record(request_key="rk-1", request_digest="d1")
        )
        self.assertTrue(created)
        self.assertNotIn("graph_json", first)
        self.assertNotIn("base_timeline_json", first)

        # Replay with same key and digest returns existing summary without sequence_batch_active.
        replay, created_again = studio_batches.insert_batch(
            _sample_record(request_key="rk-1", request_digest="d1")
        )
        self.assertFalse(created_again)
        self.assertEqual(replay["id"], first["id"])

        # Fast-path lookup returns row with request_digest.
        found = studio_batches.find_by_request_key("rk-1")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], first["id"])
        self.assertEqual(found["request_digest"], "d1")
        self.assertIsNone(studio_batches.find_by_request_key("missing-key"))

        # Same key with different digest raises idempotency_conflict (409).
        with self.assertRaises(studio_batches.BatchError) as ctx:
            studio_batches.insert_batch(
                _sample_record(request_key="rk-1", request_digest="d2")
            )
        self.assertEqual(ctx.exception.code, "idempotency_conflict")
        self.assertEqual(ctx.exception.status, 409)

    def test_per_sequence_uniqueness_and_different_sequences_allowed(self):
        for active_state in ("queued", "running", "paused"):
            with self.subTest(state=active_state):
                seq = f"seq_{active_state}"
                first, created = studio_batches.insert_batch(
                    _sample_record(sequence=seq, state=active_state)
                )
                self.assertTrue(created)
                with self.assertRaises(studio_batches.BatchError) as ctx:
                    studio_batches.insert_batch(_sample_record(sequence=seq, state="queued"))
                self.assertEqual(ctx.exception.code, "sequence_batch_active")
                self.assertEqual(ctx.exception.status, 409)
                self.assertEqual(ctx.exception.details["batch"]["id"], first["id"])

        other, created_other = studio_batches.insert_batch(
            _sample_record(sequence="seq_b", state="queued")
        )
        self.assertTrue(created_other)
        self.assertEqual(other["sequence"], "seq_b")

        # List hides finished batches by default and never exposes graph_json.
        studio_batches.update_batch(other["id"], {"state": "succeeded"}, prune_terminal=True)
        active = studio_batches.list_batches(include_finished=False)
        self.assertTrue(all(b["id"] != other["id"] for b in active))
        all_rows = studio_batches.list_batches(sequence="seq_b", include_finished=True)
        self.assertEqual([b["id"] for b in all_rows], [other["id"]])
        self.assertNotIn("graph_json", all_rows[0])
        self.assertNotIn("base_timeline_json", all_rows[0])

        # Terminal batch no longer blocks a new batch on seq_b.
        replacement, created_rep = studio_batches.insert_batch(
            _sample_record(sequence="seq_b", state="queued")
        )
        self.assertTrue(created_rep)
        self.assertNotEqual(replacement["id"], other["id"])

    def test_terminal_transition_prunes_graph_and_retains_last_20(self):
        keyed, _ = studio_batches.insert_batch(
            _sample_record(sequence="seq_a", request_key="keep-me", request_digest="dk")
        )
        studio_batches.update_batch(keyed["id"], {"state": "succeeded"}, prune_terminal=True)

        created_ids = []
        for idx in range(23):
            batch, _ = studio_batches.insert_batch(
                _sample_record(sequence="seq_a", title=f"Run {idx}")
            )
            studio_batches.update_batch(batch["id"], {"state": "succeeded"}, prune_terminal=True)
            created_ids.append(batch["id"])

        with studio_db.connect() as db:
            rows = db.execute(
                "SELECT id, request_key, graph_json, base_timeline_json FROM studio_batches WHERE sequence = 'seq_a'"
            ).fetchall()

        unkeyed = [r for r in rows if not r["request_key"]]
        keyed_rows = [r for r in rows if r["request_key"]]
        self.assertEqual(len(unkeyed), 20)
        self.assertEqual({r["id"] for r in unkeyed}, set(created_ids[-20:]))
        self.assertEqual([r["id"] for r in keyed_rows], [keyed["id"]])
        for row in rows:
            self.assertEqual(row["graph_json"], "{}")
            self.assertEqual(row["base_timeline_json"], "{}")

        # Public get_batch omits graphs; include_graph=True exposes pruned payloads.
        pub = studio_batches.get_batch(keyed["id"])
        self.assertNotIn("graph_json", pub)
        self.assertNotIn("base_timeline_json", pub)
        raw = studio_batches.get_batch(keyed["id"], include_graph=True)
        self.assertEqual(raw["graph_json"], "{}")
        self.assertEqual(raw["base_timeline_json"], "{}")

    def test_summary_queries_project_columns_and_active_prompt_ids(self):
        from contextlib import contextmanager

        running, _ = studio_batches.insert_batch(
            {
                **_sample_record(sequence="seq_a", state="running", request_key="rk-run", request_digest="dig-run"),
                "current_prompt_id": "pid-running",
            }
        )
        paused, _ = studio_batches.insert_batch(
            {
                **_sample_record(sequence="seq_b", state="paused"),
                "current_prompt_id": "pid-paused",
            }
        )
        studio_batches.insert_batch(
            {
                **_sample_record(sequence="seq_c", state="queued"),
                "current_prompt_id": None,
            }
        )
        studio_batches.insert_batch(
            {
                **_sample_record(sequence="seq_d", state="queued"),
                "current_prompt_id": "",
            }
        )
        studio_batches.insert_batch(
            {
                **_sample_record(sequence="seq_done", state="succeeded"),
                "current_prompt_id": "pid-terminal",
            }
        )

        executed_sql: list[str] = []
        fetched_columns: list[set[str]] = []
        orig_connect = studio_db.connect

        class _TracingCursor:
            def __init__(self, cursor):
                self._cursor = cursor

            def fetchall(self):
                rows = self._cursor.fetchall()
                for row in rows:
                    fetched_columns.append(set(row.keys()))
                return rows

            def fetchone(self):
                row = self._cursor.fetchone()
                if row is not None:
                    fetched_columns.append(set(row.keys()))
                return row

            def __getattr__(self, name):
                return getattr(self._cursor, name)

        class _TracingConn:
            def __init__(self, conn):
                self._conn = conn

            def execute(self, sql, params=()):
                executed_sql.append(sql)
                return _TracingCursor(self._conn.execute(sql, params))

            def __getattr__(self, name):
                return getattr(self._conn, name)

        @contextmanager
        def _tracing_connect():
            with orig_connect() as conn:
                yield _TracingConn(conn)

        forbidden_cols = {"graph_json", "base_timeline_json", "request_digest"}
        with mock.patch.object(studio_db, "connect", side_effect=_tracing_connect):
            active_list = studio_batches.list_batches(include_finished=False)
            seq_list = studio_batches.list_batches(sequence="seq_a", include_finished=True)
            single = studio_batches.get_batch(running["id"], include_graph=False)
            found_active = studio_batches._find_active_batch_for_sequence("seq_a")
            unfinished = studio_batches._list_unfinished_batches()

        self.assertEqual(len(active_list), 4)
        self.assertEqual([b["id"] for b in seq_list], [running["id"]])
        self.assertIsNotNone(single)
        self.assertEqual(single["id"], running["id"])
        self.assertIsNotNone(found_active)
        self.assertEqual(found_active["id"], running["id"])
        self.assertGreaterEqual(len(unfinished), 1)
        self.assertGreaterEqual(len(executed_sql), 5)
        for sql in executed_sql:
            self.assertNotIn("SELECT *", sql.upper())
            for col in forbidden_cols:
                self.assertNotIn(col, sql)
        self.assertTrue(fetched_columns)
        for cols in fetched_columns:
            self.assertTrue(cols.isdisjoint(forbidden_cols), f"Unexpected heavy columns selected: {cols & forbidden_cols}")

        # include_graph=True still returns heavy payload columns and request_digest.
        with_graph = studio_batches.get_batch(running["id"], include_graph=True)
        self.assertIsNotNone(with_graph)
        self.assertIn("graph_json", with_graph)
        self.assertIn("base_timeline_json", with_graph)
        self.assertEqual(with_graph["request_digest"], "dig-run")

        # _list_active_prompt_ids returns only non-empty prompt IDs for active batches
        # and uses the partial covering index.
        self.assertEqual(studio_batches._list_active_prompt_ids(), {"pid-running", "pid-paused"})
        with studio_db.connect() as db:
            plan_rows = db.execute(f"EXPLAIN QUERY PLAN {studio_batches._ACTIVE_PROMPT_IDS_SQL}").fetchall()
        plan_text = " ".join(str(row[3]) for row in plan_rows)
        self.assertIn("COVERING INDEX idx_studio_batches_active_prompts", plan_text)

        # StudioBatchRunner.list_batches(sequence=...) calls list_batches once and uses _list_active_prompt_ids.
        fake_server = types.SimpleNamespace(
            prompt_queue=types.SimpleNamespace(get_current_queue_volatile=lambda: ([], [])),
            loop=None,
        )
        runner = studio_batches.StudioBatchRunner(fake_server)
        with (
            mock.patch.object(studio_batches, "list_batches", wraps=studio_batches.list_batches) as spy_list,
            mock.patch.object(
                studio_batches,
                "_list_active_prompt_ids",
                wraps=studio_batches._list_active_prompt_ids,
            ) as spy_pids,
            mock.patch.object(
                studio_batches,
                "active_sequence_prompts",
                return_value=[],
            ) as spy_prompts,
        ):
            payload = asyncio.run(runner.list_batches(sequence="seq_a", include_finished=True))

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["active_batch_id"], running["id"])
        self.assertEqual([b["id"] for b in payload["batches"]], [running["id"]])
        self.assertEqual(payload["sequence_prompts"], [])
        self.assertEqual(spy_list.call_count, 1)
        spy_list.assert_called_once_with(sequence="seq_a", include_finished=True)
        spy_pids.assert_called_once_with()
        spy_prompts.assert_called_once_with(
            fake_server,
            "seq_a",
            exclude_ids={"pid-running", "pid-paused"},
        )
        self.assertEqual(paused["state"], "paused")

    def test_prepare_batch_step_bakes_trim_rolls_seed_and_validates_eligibility(self):
        tl = {
            "prompt": "global",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 73,
                    "prompt": "first",
                    "seed": 100,
                    "seed_mode": "randomize",
                    "trim_in": 5,
                    "trim_out": 40,
                    "patches": [
                        {
                            "id": "p1",
                            "kind": "ai_chunk",
                            "in_frame": 10,
                            "out_frame": 30,
                            "guide_frame": 15,
                            "snapped_start": 5,
                            "snapped_end": 39,
                        },
                        {
                            "id": "p_take",
                            "kind": "take",
                            "in_frame": 0,
                            "out_frame": 10,
                        },
                    ],
                    "previews": [
                        {"frame": 2, "shot": 1},
                        {"frame": 10, "shot": 2},
                    ],
                }
            ],
        }
        snapshot = copy.deepcopy(tl)
        seeds = iter([100, 999999])
        result = studio_batches.prepare_batch_step(
            tl,
            {
                "kind": "box",
                "id": "b1",
                "number": 1,
                "label": "Clip 1",
                "unfreeze_ending": True,
                "defer_full_video": True,
            },
            context_frames=39,
            next_seed=lambda: next(seeds),
        )
        # Caller dict is untouched.
        self.assertEqual(tl, snapshot)
        self.assertTrue(result["changed"])
        self.assertEqual(
            result["request"],
            {"render_box": 1, "unfreeze_ending": True, "defer_full_video": True},
        )
        self.assertEqual(result["display_label"], "Clip 1")
        box = result["timeline"]["boxes"][0]
        self.assertEqual(box["frames"], 35)
        self.assertTrue(box["exact"])
        self.assertNotIn("trim_in", box)
        self.assertNotIn("trim_out", box)
        self.assertEqual(box["seed"], 999999)
        self.assertEqual(
            box["patches"],
            [
                {
                    "id": "p1",
                    "kind": "ai_chunk",
                    "in_frame": 5,
                    "out_frame": 25,
                    "guide_frame": 10,
                    "snapped_start": None,
                    "snapped_end": None,
                }
            ],
        )
        self.assertEqual(box["previews"], [{"frame": 5, "shot": 2}])
        self.assertIsNotNone(result["mutation"])
        self.assertEqual(result["mutation"]["kind"], "box")
        self.assertEqual(result["mutation"]["box_id"], "b1")

        # Pre-flight ruling #1: transient flags are only set when truthy, and kwarg overrides step.
        no_flags = studio_batches.prepare_batch_step(
            {"boxes": [{"id": "b1", "frames": 73, "seed": 42, "seed_mode": "fixed"}]},
            {"kind": "box", "id": "b1", "number": 1},
        )
        self.assertEqual(no_flags["request"], {"render_box": 1})
        self.assertFalse(no_flags["changed"])
        self.assertIsNone(no_flags["mutation"])

        override_false = studio_batches.prepare_batch_step(
            {"boxes": [{"id": "b1", "frames": 73, "seed": 42, "seed_mode": "fixed"}]},
            {"kind": "box", "id": "b1", "defer_full_video": True, "unfreeze_ending": False},
            defer_full_video=False,
        )
        self.assertEqual(override_false["request"], {"render_box": 1})

        # Continuing follower snaps baked trim to H3 grid and clears exact.
        with_follower = {
            "boxes": [
                {"id": "b1", "frames": 73, "exact": True, "trim_in": 0, "trim_out": 40, "seed": 7, "seed_mode": "fixed"},
                {"id": "b2", "frames": 34, "cut": False, "seed": 8, "seed_mode": "fixed"},
            ]
        }
        snapped = studio_batches.prepare_batch_step(
            with_follower,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
        )
        self.assertEqual(snapped["timeline"]["boxes"][0]["frames"], 39)
        self.assertNotIn("exact", snapped["timeline"]["boxes"][0])

        # Default next_seed produces distinct uint64 seed.
        rolled = studio_batches.prepare_batch_step(
            {"boxes": [{"id": "b1", "frames": 73, "seed": 123, "seed_mode": "randomize"}]},
            {"kind": "box", "id": "b1", "number": 1},
        )
        new_seed = rolled["timeline"]["boxes"][0]["seed"]
        self.assertIsInstance(new_seed, int)
        self.assertNotEqual(new_seed, 123)
        self.assertGreaterEqual(new_seed, 0)
        self.assertLessEqual(new_seed, timeline.MAX_SEED)

        # Ineligible boxes raise BatchError(400).
        for label, bad_box in (
            ("freeze", {"id": "b1", "frames": 73, "freeze": {"frames": 24, "source_take": "t1"}}),
            ("imported", {"id": "b1", "frames": 73, "imported": True}),
            ("source_take", {"id": "b1", "frames": 73, "source_take": "t1"}),
        ):
            with self.subTest(ineligible=label):
                with self.assertRaises(studio_batches.BatchError) as ctx:
                    studio_batches.prepare_batch_step(
                        {"boxes": [bad_box]},
                        {"kind": "box", "id": "b1", "number": 1},
                    )
                self.assertEqual(ctx.exception.status, 400)

        # Layer inherits box seed_mode="randomize", rolls only layer seed, sets render_layer.
        layer_tl = {
            "boxes": [
                {
                    "id": "b1",
                    "frames": 73,
                    "seed": 50,
                    "seed_mode": "randomize",
                    "layers": [{"id": "l1", "label": "Alt cam", "seed": 77}],
                }
            ]
        }
        layer_res = studio_batches.prepare_batch_step(
            layer_tl,
            {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "unfreeze_ending": True, "defer_full_video": True},
            next_seed=lambda: 8888,
        )
        self.assertTrue(layer_res["changed"])
        self.assertEqual(layer_res["request"], {"render_layer": "l1", "defer_full_video": True})
        self.assertEqual(layer_res["timeline"]["boxes"][0]["seed"], 50)
        self.assertEqual(layer_res["timeline"]["boxes"][0]["layers"][0]["seed"], 8888)
        self.assertEqual(layer_res["mutation"]["kind"], "layer")
        self.assertEqual(layer_res["mutation"]["layer_id"], "l1")

        # Bridge: bypassed raises 400; non-bypassed kept bridge returns render_bridge and changed=False.
        bypassed_tl = {
            "boxes": [
                {"id": "b1", "frames": 73, "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "seed": 2},
            ],
            "bridges": [{"before": "b2", "frames": 12, "bypass": True}],
        }
        with self.assertRaises(studio_batches.BatchError) as ctx:
            studio_batches.prepare_batch_step(bypassed_tl, {"kind": "bridge", "id": "b2", "number": 2})
        self.assertEqual(ctx.exception.status, 400)

        kept_tl = {
            "boxes": [
                {"id": "b1", "frames": 73, "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "seed": 2},
            ],
            "bridges": [{"before": "b2", "frames": 12}],
        }
        bridge_res = studio_batches.prepare_batch_step(
            kept_tl,
            {"kind": "bridge", "id": "b2", "number": 2, "defer_full_video": True},
        )
        self.assertFalse(bridge_res["changed"])
        self.assertIsNone(bridge_res["mutation"])
        self.assertEqual(bridge_res["request"], {"render_bridge": "b2", "defer_full_video": True})

    def test_targeted_project_merge_preserves_concurrent_edits(self):
        pid = "proj_merge"
        seq = "seq_merge"
        initial_tl = {
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "p1", "seed": 1},
                {
                    "id": "b2",
                    "frames": 73,
                    "exact": True,
                    "prompt": "p2",
                    "seed": 100,
                    "seed_mode": "randomize",
                    "trim_in": 5,
                    "trim_out": 40,
                },
                {"id": "b3", "frames": 73, "prompt": "p3", "seed": 3},
            ],
        }
        r1 = project_store.save_current(pid, title="Merge Demo", sequence=seq, timeline=initial_tl)
        self.assertEqual(r1["revision"], 1)

        # Prepare step for Box 2 against rev 1 snapshot.
        prep = studio_batches.prepare_batch_step(
            initial_tl,
            {"kind": "box", "id": "b2", "number": 2},
            next_seed=lambda: 424242,
        )
        self.assertTrue(prep["changed"])

        # Concurrent user edit: Box 3 prompt changes and Box 1 gains a preview receipt (rev 2).
        edited_tl = copy.deepcopy(initial_tl)
        edited_tl["boxes"][0]["previews"] = [{"frame": 0, "file": "guide_b1.png"}]
        edited_tl["boxes"][2]["prompt"] = "p3 edited by user"
        r2 = project_store.save_current(
            pid,
            title="Merge Demo",
            sequence=seq,
            timeline=edited_tl,
            expected_revision=1,
        )
        self.assertEqual(r2["revision"], 2)

        with mock.patch("h3_continuity.project_store._notify_project_updated") as notify:
            merged = studio_batches.merge_step_mutation_to_project(pid, seq, prep["mutation"])
        self.assertTrue(merged)
        notify.assert_called_once()
        self.assertEqual(notify.call_args.kwargs.get("client_id"), "h3c-server-batch")

        final = project_store.load_current(pid)
        self.assertEqual(final["revision"], 3)
        boxes = final["timeline"]["boxes"]
        self.assertEqual(boxes[0]["previews"], [{"frame": 0, "file": "guide_b1.png"}])
        self.assertEqual(boxes[1]["seed"], 424242)
        # Box 3 continues Box 2 (cut is falsy), so visible 35 frames snap to the continuing grid (34) and clear exact.
        self.assertEqual(boxes[1]["frames"], 34)
        self.assertNotIn("exact", boxes[1])
        self.assertNotIn("trim_in", boxes[1])
        self.assertNotIn("trim_out", boxes[1])
        self.assertEqual(boxes[2]["prompt"], "p3 edited by user")

        # Retries on transient revision conflict and returns False on mismatched sequence / missing target.
        orig_save = project_store.save_current
        calls = []

        def flaky_save(*args, **kwargs):
            calls.append(kwargs.get("client_id"))
            if len(calls) == 1:
                return {"conflict": True, "revision": 3}
            return orig_save(*args, **kwargs)

        layer_mut = {
            "kind": "box",
            "box_id": "b3",
            "set": {"seed": 777},
            "delete": [],
        }
        with mock.patch("h3_continuity.project_store.save_current", side_effect=flaky_save):
            self.assertTrue(studio_batches.merge_step_mutation_to_project(pid, seq, layer_mut))
        self.assertEqual(calls, ["h3c-server-batch", "h3c-server-batch"])
        self.assertEqual(project_store.load_current(pid)["timeline"]["boxes"][2]["seed"], 777)

        self.assertFalse(studio_batches.merge_step_mutation_to_project(pid, "wrong_seq", layer_mut))
        self.assertFalse(studio_batches.merge_step_mutation_to_project("missing", seq, layer_mut))

    def test_takes_busy_and_delete_project_batch_interaction(self):
        seq = "seq_busy"
        pid = "proj_busy"
        folder = store.sequence_dir(str(self.root / "output" / "h3_sequences"), seq)
        project_store.save_current(
            pid,
            title="Busy Project",
            sequence=seq,
            timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]},
        )

        # No batch -> not busy.
        self.assertFalse(takes.busy(folder))

        # Queued and running -> busy; delete_project rejected with takes.BUSY.
        batch, _ = studio_batches.insert_batch(_sample_record(sequence=seq, project_id=pid, state="queued"))
        self.assertTrue(takes.busy(folder))
        with self.assertRaisesRegex(ValueError, takes.BUSY.rstrip(".")):
            project_store.delete_project(pid)

        studio_batches.update_batch(batch["id"], {"state": "running"})
        self.assertTrue(takes.busy(folder))
        with self.assertRaisesRegex(ValueError, takes.BUSY.rstrip(".")):
            project_store.delete_project(pid)

        # Paused -> NOT busy; delete_project succeeds and auto-cancels the paused batch.
        studio_batches.update_batch(batch["id"], {"state": "paused", "pause_reason": "user_paused"})
        self.assertFalse(takes.busy(folder))
        res = project_store.delete_project(pid)
        self.assertTrue(res["ok"])
        after = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(after["state"], "cancelled")
        self.assertEqual(after["graph_json"], "{}")
        self.assertEqual(after["base_timeline_json"], "{}")

        # Succeeded -> NOT busy.
        batch2, _ = studio_batches.insert_batch(_sample_record(sequence=seq, state="succeeded"))
        studio_batches.update_batch(batch2["id"], {"state": "succeeded"}, prune_terminal=True)
        self.assertFalse(takes.busy(folder))

        # If another project shares the same sequence, deleting one does NOT cancel the paused batch.
        shared_seq = "seq_shared"
        project_store.save_current(
            "p_shared_1",
            title="Shared 1",
            sequence=shared_seq,
            timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]},
        )
        project_store.save_current(
            "p_shared_2",
            title="Shared 2",
            sequence=shared_seq,
            timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]},
        )
        shared_batch, _ = studio_batches.insert_batch(
            _sample_record(sequence=shared_seq, project_id="p_shared_1", state="paused")
        )
        project_store.delete_project("p_shared_1")
        self.assertEqual(studio_batches.get_batch(shared_batch["id"])["state"], "paused")
        project_store.delete_project("p_shared_2")
        self.assertEqual(studio_batches.get_batch(shared_batch["id"])["state"], "cancelled")

    def test_takes_busy_and_delete_project_delivery_queue_lifecycle(self):
        from h3_continuity import delivery_queue

        seq = "seq_dq_busy"
        pid = "proj_dq_busy"
        folder = store.sequence_dir(str(self.root / "output" / "h3_sequences"), seq)
        project_store.save_current(
            pid,
            title="DQ Busy Project",
            sequence=seq,
            timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]},
        )
        self.assertFalse(takes.busy(folder))

        delivery_queue._reset_runner_for_tests()
        self.addCleanup(delivery_queue._reset_runner_for_tests)
        sent = []

        class _FakeServer:
            def send_sync(self, event, payload):
                sent.append((event, payload))

        runner = delivery_queue.get_runner(_FakeServer())

        # Idle queued job (no active runner draining it) must NOT block takes.busy.
        job = delivery_queue.enqueue_jobs(
            {"name": seq, "quality": "master", "profile": "prores_422_mov"},
            check_available=False,
        )[0]
        self.assertFalse(takes.busy(folder))

        # Queued job actively scheduled to drain on the runner DOES block takes.busy.
        with runner._state_lock:
            runner._active_job_id = "other_active_job"
            runner._requested_sequences.add(seq)
        try:
            self.assertTrue(takes.busy(folder))
            with self.assertRaisesRegex(ValueError, takes.BUSY.rstrip(".")):
                project_store.delete_project(pid)
        finally:
            with runner._state_lock:
                runner._active_job_id = None
                runner._requested_sequences.clear()
        self.assertFalse(takes.busy(folder))

        # Running job blocks takes.busy and delete_project.
        claimed = delivery_queue.claim_next_queued_job(sequence=seq)
        self.assertIsNotNone(claimed)
        self.assertTrue(takes.busy(folder))
        with self.assertRaisesRegex(ValueError, takes.BUSY.rstrip(".")):
            project_store.delete_project(pid)

        delivery_queue.complete_job(job["id"], state="cancelled")
        self.assertFalse(takes.busy(folder))

        # Transactional cancellation inside delete_project and delete_projects with real takes.busy (unmocked).
        queued_single = delivery_queue.enqueue_jobs(
            {"name": seq, "quality": "master", "profile": "prores_422_mov"},
            check_available=False,
        )[0]
        self.assertFalse(takes.busy(folder))
        res = project_store.delete_project(pid)
        self.assertTrue(res["ok"])
        self.assertEqual(delivery_queue.get_job(queued_single["id"])["state"], "cancelled")
        self.assertTrue(any(ev == "h3c-delivery-queue-updated" and p.get("job", {}).get("id") == queued_single["id"] for ev, p in sent))

        # Bulk delete_projects cancels unshared queued jobs and leaves shared ones queued (real takes.busy).
        shared_seq = "seq_dq_shared"
        unshared_seq = "seq_dq_unshared"
        project_store.save_current("p_dq_s1", title="S1", sequence=shared_seq, timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]})
        project_store.save_current("p_dq_s2", title="S2", sequence=shared_seq, timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]})
        project_store.save_current("p_dq_u1", title="U1", sequence=unshared_seq, timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]})
        q_shared = delivery_queue.enqueue_jobs({"name": shared_seq, "quality": "master", "profile": "prores_422_mov"}, check_available=False)[0]
        q_unshared = delivery_queue.enqueue_jobs({"name": unshared_seq, "quality": "master", "profile": "prores_422_mov"}, check_available=False)[0]
        sent.clear()
        bulk_res = project_store.delete_projects(["p_dq_s1", "p_dq_u1"])
        self.assertTrue(bulk_res["ok"])
        self.assertEqual(delivery_queue.get_job(q_shared["id"])["state"], "queued")
        self.assertEqual(delivery_queue.get_job(q_unshared["id"])["state"], "cancelled")
        self.assertTrue(any(ev == "h3c-delivery-queue-updated" and p.get("job", {}).get("id") == q_unshared["id"] for ev, p in sent))

    def test_background_video_cancel_clears_builds_registry_without_sticky_error(self):
        from h3_continuity import nodes

        seq = "seq_cancel_reg"
        folder = store.sequence_dir(str(self.root / "output" / "h3_sequences"), seq)
        os.makedirs(folder, exist_ok=True)
        plan = {
            "folder": folder,
            "name": seq,
            "kind": "delivery",
            "fingerprint": "fp_cancel_test_1234",
            "build_fingerprint": "fp_cancel_test_1234",
            "check_cancel": lambda: (_ for _ in ()).throw(takes.RequestCancelled()),
        }
        with mock.patch.object(nodes, "_notify"):
            note = nodes._start_full_video(plan)
            self.assertEqual(note, nodes.BUILDING)
            nodes.wait_full_video(folder, timeout=2.0)

        state = nodes.full_video_state(folder, "delivery")
        self.assertFalse(state["building"])
        self.assertIsNone(state["error"])
        self.assertIsNone(state["fingerprint"])

    def test_takes_busy_detects_background_video_builds_and_draft_tasks(self):
        from h3_continuity import nodes, partial_video, track_output

        seq = "seq_bg_busy"
        pid = "proj_bg_busy"
        user_dir = self.root / "user"
        user_dir.mkdir(parents=True, exist_ok=True)
        seq_root = self.root / "output" / "h3_sequences"
        folder = store.sequence_dir(str(seq_root), seq)
        os.makedirs(folder, exist_ok=True)
        (Path(folder) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current(
            pid,
            title="BG Busy Project",
            sequence=seq,
            timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]},
        )

        # 1) nodes._BUILDS active thread blocks takes.busy and delete_project(delete_media=True).
        gate = threading.Event()
        worker = threading.Thread(target=gate.wait, daemon=True)
        worker.start()
        build_key = (os.path.normcase(folder), "draft")
        try:
            with nodes._BUILDS_LOCK:
                nodes._BUILDS[build_key] = {"fingerprint": "fp", "thread": worker, "error": None}
            self.assertTrue(nodes.has_active_video_build(folder))
            self.assertTrue(takes.busy(folder))
            with self.assertRaisesRegex(ValueError, takes.BUSY.rstrip(".")):
                project_store.delete_project(pid, delete_media=True)
            self.assertIsNotNone(project_store.load_current(pid))
            self.assertTrue(os.path.isdir(folder))
        finally:
            gate.set()
            worker.join(timeout=5.0)
            with nodes._BUILDS_LOCK:
                nodes._BUILDS.pop(build_key, None)
        self.assertFalse(takes.busy(folder))

        # 2) partial_video._JOBS active thread blocks takes.busy.
        gate_partial = threading.Event()
        worker_partial = threading.Thread(target=gate_partial.wait, daemon=True)
        worker_partial.start()
        partial_key = os.path.normcase(folder)
        try:
            with partial_video._LOCK:
                partial_video._JOBS[partial_key] = {"fingerprint": "fp", "thread": worker_partial, "error": None}
            self.assertTrue(nodes.has_active_video_build(folder))
            self.assertTrue(takes.busy(folder))
        finally:
            gate_partial.set()
            worker_partial.join(timeout=5.0)
            with partial_video._LOCK:
                partial_video._JOBS.pop(partial_key, None)
        self.assertFalse(takes.busy(folder))

        # 3) track_output._JOBS active thread blocks takes.busy.
        gate_track = threading.Event()
        worker_track = threading.Thread(target=gate_track.wait, daemon=True)
        worker_track.start()
        track_key = (os.path.normcase(folder), "full", "draft")
        try:
            with track_output._LOCK:
                track_output._JOBS[track_key] = {"key": "fp", "thread": worker_track, "error": ""}
            self.assertTrue(nodes.has_active_video_build(folder))
            self.assertTrue(takes.busy(folder))
        finally:
            gate_track.set()
            worker_track.join(timeout=5.0)
            with track_output._LOCK:
                track_output._JOBS.pop(track_key, None)
        self.assertFalse(takes.busy(folder))

        # 3b) In-flight request_video_build tracking blocks takes.busy.
        req_key = nodes._begin_video_build_request(folder)
        try:
            self.assertTrue(nodes.has_active_video_build(folder))
            self.assertTrue(takes.busy(folder))
        finally:
            nodes._end_video_build_request(req_key)
        self.assertFalse(takes.busy(folder))

        # 4) StudioBatchRunner._draft_tasks unfinished task blocks takes.busy and delete_project.
        class _FakeTask:
            def __init__(self):
                self._done = False

            def done(self):
                return self._done

        fake_prompt_queue = types.SimpleNamespace(get_current_queue_volatile=lambda: ([], []))
        fake_instance = types.SimpleNamespace(send_sync=lambda *a, **kw: None, prompt_queue=fake_prompt_queue)
        runner = studio_batches.StudioBatchRunner(fake_instance)
        fake_instance._h3c_studio_batches = runner
        fake_server_mod = types.SimpleNamespace(PromptServer=types.SimpleNamespace(instance=fake_instance))
        fake_task = _FakeTask()
        with runner._draft_tasks_lock:
            runner._draft_tasks[seq] = {(fake_task, threading.Event())}

        with (
            mock.patch.dict(sys.modules, {"server": fake_server_mod}),
            mock.patch("folder_paths.get_user_directory", return_value=str(user_dir)),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
        ):
            self.assertTrue(studio_batches.has_active_draft_build(folder))
            self.assertTrue(takes.busy(folder))
            with self.assertRaisesRegex(ValueError, takes.BUSY.rstrip(".")):
                project_store.delete_project(pid, delete_media=True)
            self.assertIsNotNone(project_store.load_current(pid))
            self.assertTrue(os.path.isdir(folder))

            # Once the draft task finishes, takes.busy returns False and delete_project succeeds.
            fake_task._done = True
            self.assertFalse(studio_batches.has_active_draft_build(folder))
            self.assertFalse(takes.busy(folder))
            res = project_store.delete_project(pid, delete_media=True)
            self.assertTrue(res["ok"])
            self.assertTrue(res["media_deleted"])
            self.assertIsNone(project_store.load_current(pid))
            self.assertFalse(os.path.exists(folder))

    def test_delete_project_cancels_paused_batch_and_emits_ws_updates(self):
        seq = "seq_ws_cancel"
        pid = "proj_ws_cancel"
        user_dir = self.root / "user"
        user_dir.mkdir(parents=True, exist_ok=True)
        seq_root = self.root / "output" / "h3_sequences"
        folder = store.sequence_dir(str(seq_root), seq)
        os.makedirs(folder, exist_ok=True)
        (Path(folder) / "seg_0001.mp4").write_bytes(b"video")

        project_store.save_current(
            pid,
            title="WS Cancel Project",
            sequence=seq,
            timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]},
        )
        batch, _ = studio_batches.insert_batch(
            _sample_record(sequence=seq, project_id=pid, state="paused")
        )

        emitted = []
        fake_prompt_queue = types.SimpleNamespace(get_current_queue_volatile=lambda: ([], []))
        fake_instance = types.SimpleNamespace(
            send_sync=lambda event, payload, sid=None: emitted.append((event, payload, sid)),
            prompt_queue=fake_prompt_queue,
        )
        runner = studio_batches.StudioBatchRunner(fake_instance)
        fake_instance._h3c_studio_batches = runner
        fake_server_mod = types.SimpleNamespace(PromptServer=types.SimpleNamespace(instance=fake_instance))

        with (
            mock.patch.dict(sys.modules, {"server": fake_server_mod}),
            mock.patch("folder_paths.get_user_directory", return_value=str(user_dir)),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
        ):
            res = project_store.delete_project(pid, delete_media=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["media_deleted"])
        self.assertFalse(os.path.exists(folder))
        after = studio_batches.get_batch(batch["id"])
        self.assertEqual(after["state"], "cancelled")
        ws_events = [payload for event, payload, _sid in emitted if event == "h3c-batch-updated"]
        self.assertEqual(len(ws_events), 1)
        self.assertEqual(ws_events[0]["batch_id"], batch["id"])
        self.assertEqual(ws_events[0]["state"], "cancelled")
        self.assertEqual(ws_events[0]["sequence"], seq)
        self.assertEqual((ws_events[0]["error"] or {}).get("code"), "project_deleted")

    def test_delete_project_ws_emit_error_does_not_leak_staged_delete(self):
        seq = "seq_ws_emit_err"
        pid = "proj_ws_emit_err"
        user_dir = self.root / "user"
        user_dir.mkdir(parents=True, exist_ok=True)
        seq_root = self.root / "output" / "h3_sequences"
        folder = store.sequence_dir(str(seq_root), seq)
        os.makedirs(folder, exist_ok=True)
        (Path(folder) / "seg_0001.mp4").write_bytes(b"video")

        project_store.save_current(
            pid,
            title="WS Emit Error Project",
            sequence=seq,
            timeline={"prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p", "seed": 1}]},
        )
        batch, _ = studio_batches.insert_batch(
            _sample_record(sequence=seq, project_id=pid, state="paused")
        )

        def _broken_send(*args):
            if len(args) == 3:
                raise TypeError("2-arg only")
            raise RuntimeError("ws transport failed")

        fake_prompt_queue = types.SimpleNamespace(get_current_queue_volatile=lambda: ([], []))
        fake_instance = types.SimpleNamespace(send_sync=_broken_send, prompt_queue=fake_prompt_queue)
        runner = studio_batches.StudioBatchRunner(fake_instance)
        fake_instance._h3c_studio_batches = runner
        fake_server_mod = types.SimpleNamespace(PromptServer=types.SimpleNamespace(instance=fake_instance))

        with (
            mock.patch.dict(sys.modules, {"server": fake_server_mod}),
            mock.patch("folder_paths.get_user_directory", return_value=str(user_dir)),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None),
        ):
            res = project_store.delete_project(pid, delete_media=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["media_deleted"])
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(studio_batches.get_batch(batch["id"])["state"], "cancelled")
        with project_store.LOCK:
            self.assertEqual(len(project_store._ACTIVE_STAGED_DELETES), 0)


# ---------------------------------------------------------------------------
# Task 2: StudioBatchRunner coordinator, recovery, isolation, & HTTP routes
# ---------------------------------------------------------------------------

class _FakeNodeReplaceManager:
    def __init__(self):
        self.calls = 0

    def apply_replacements(self, prompt):
        self.calls += 1


class _FakePromptQueue:
    def __init__(self):
        self.mutex = threading.RLock()
        self.currently_running = {}
        self.queue = []
        self.history = {}
        self.deleted_ids = []
        self.interrupted_ids = []
        self.put_calls = []

    def put(self, item):
        with self.mutex:
            self.queue.append(item)
            self.put_calls.append(item)

    def delete_queue_item(self, predicate):
        with self.mutex:
            kept = []
            removed = False
            for row in self.queue:
                if not removed and predicate(row):
                    self.deleted_ids.append(row[1])
                    removed = True
                else:
                    kept.append(row)
            self.queue = kept
            return removed

    def interrupt_if_running(self, prompt_id):
        with self.mutex:
            for key, row in list(self.currently_running.items()):
                if len(row) > 1 and row[1] == prompt_id:
                    self.interrupted_ids.append(prompt_id)
                    del self.currently_running[key]
                    self.history[prompt_id] = {
                        "prompt": row,
                        "outputs": {},
                        "status": {
                            "status_str": "error",
                            "completed": False,
                            "messages": [["execution_interrupted", {"prompt_id": prompt_id}]],
                        },
                    }
                    return True
            return False

    def get_current_queue_volatile(self):
        with self.mutex:
            return list(self.currently_running.values()), list(self.queue)

    def get_history(self, prompt_id=None):
        with self.mutex:
            if prompt_id is None:
                return dict(self.history)
            return {prompt_id: self.history[prompt_id]} if prompt_id in self.history else {}

    def start_prompt(self, prompt_id):
        with self.mutex:
            for idx, row in enumerate(self.queue):
                if row[1] == prompt_id:
                    self.queue.pop(idx)
                    self.currently_running[prompt_id] = row
                    return row
            raise KeyError(f"Prompt {prompt_id!r} not pending")

    def complete_prompt(self, prompt_id, *, status_str="success", completed=True, messages=None):
        with self.mutex:
            row = self.currently_running.pop(prompt_id, None)
            if row is None:
                for idx, item in enumerate(self.queue):
                    if item[1] == prompt_id:
                        row = self.queue.pop(idx)
                        break
            self.history[prompt_id] = {
                "prompt": row,
                "outputs": {},
                "status": {
                    "status_str": status_str,
                    "completed": completed,
                    "messages": messages if messages is not None else [],
                },
            }


class _FakePromptServer:
    def __init__(self):
        self.prompt_queue = _FakePromptQueue()
        self.number = 1
        self.node_replace_manager = _FakeNodeReplaceManager()
        self.events = []
        self.on_prompt_calls = 0
        self.on_prompt_hook = None
        self.app = web.Application()
        self.routes = web.RouteTableDef()

    def trigger_on_prompt(self, json_data):
        self.on_prompt_calls += 1
        if callable(self.on_prompt_hook):
            return self.on_prompt_hook(json_data)
        return json_data

    def send_sync(self, event, data, sid=None):
        self.events.append((event, data, sid))


def _make_batch_body(
    *,
    sequence: str = "seq_run",
    project_id: str = "",
    mode: str = "steps",
    timeline_doc: dict | None = None,
    steps: list[dict] | None = None,
    request_key: str | None = None,
    title: str = "Batch Run",
    context_frames: int = 39,
    outputs: list[str] | None = None,
    workflow: dict | None = None,
) -> dict:
    if timeline_doc is None:
        timeline_doc = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 11, "seed_mode": "fixed",
                 "layers": [{"id": "l1", "seed": 22}],
                 "switch": {"start": "b1", "fade": 0, "cuts": [{"at": 36, "to": "l1"}]}},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 33, "seed_mode": "fixed"},
            ],
            "bridges": [{"before": "b2", "frames": 12}],
        }
    if steps is None:
        if mode == "steps":
            steps = [
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1", "unfreeze_ending": True},
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "label": "Clip 1 · Alt"},
                {"kind": "bridge", "id": "b2", "number": 2, "label": "Bridge before Clip 2"},
            ]
        else:
            steps = [{"kind": "next", "label": f"Run {i + 1}"} for i in range(3)]
    prompt = {
        "1": {
            "class_type": "H3C_Timeline",
            "inputs": {
                "name": sequence,
                "width": 1344,
                "height": 768,
                "context_frames": context_frames,
                "carry_audio": True,
                "ref_image_size": "match",
                "timeline": json.dumps(timeline_doc),
            },
        },
        "2": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["1", 0]}},
    }
    body = {
        "sequence": sequence,
        "project_id": project_id,
        "title": title,
        "mode": mode,
        "timeline_node": "1",
        "context_frames": context_frames,
        "steps": steps,
        "prompt": prompt,
        "outputs": outputs if outputs is not None else ["2"],
        "workflow": workflow if workflow is not None else {"nodes": []},
        "base_timeline": copy.deepcopy(timeline_doc),
    }
    if request_key is not None:
        body["request_key"] = request_key
    return body


class StudioBatchRunnerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(mock.patch.stopall)
        mock.patch(
            "folder_paths.get_system_user_directory",
            side_effect=lambda name="system": str(self.root / name),
        ).start()
        mock.patch(
            "h3_continuity.nodes.sequences_root",
            return_value=str(self.root / "output" / "h3_sequences"),
        ).start()
        mock.patch("h3_continuity.takes._queue", return_value=([], [])).start()
        self.server = _FakePromptServer()
        self.validated_prompts = []

        async def _validator(prompt_id, prompt, outputs):
            self.validated_prompts.append((prompt_id, copy.deepcopy(prompt), list(outputs)))
            return (True, None, list(outputs), {})

        self.validator = _validator
        self.runner = studio_batches.StudioBatchRunner(self.server, poll_interval=0.05, validator=self.validator)

    async def asyncTearDown(self):
        await self.runner.close()

    async def test_steps_mode_executes_sequentially_with_unfreeze_and_defer_flags(self):
        body = _make_batch_body()
        with mock.patch("h3_continuity.story_vram.enqueue_release_gate_if_needed") as gate:
            batch, created = await self.runner.create_batch(body)

        self.assertTrue(created)
        self.assertEqual(batch["state"], "running")
        self.assertEqual(batch["current_index"], 0)
        self.assertIsNotNone(batch["current_prompt_id"])
        self.assertGreaterEqual(self.server.on_prompt_calls, 2)
        self.assertGreaterEqual(self.server.node_replace_manager.calls, 2)
        gate.assert_called_once()

        # Step 0 is in prompt_queue with render_box=1, unfreeze_ending=True, defer_full_video=True, and NO client_id.
        self.assertEqual(len(self.server.prompt_queue.queue), 1)
        row0 = self.server.prompt_queue.queue[0]
        pid0 = row0[1]
        tl0 = json.loads(row0[2]["1"]["inputs"]["timeline"])
        extra0 = row0[3]
        self.assertEqual(tl0.get("render_box"), 1)
        self.assertTrue(tl0.get("unfreeze_ending"))
        self.assertTrue(tl0.get("defer_full_video"))
        self.assertNotIn("client_id", extra0)
        self.assertEqual(extra0["h3c_batch"]["batch_id"], batch["id"])
        self.assertEqual(extra0["h3c_batch"]["sequence"], "seq_run")
        self.assertEqual(extra0["h3c_batch"]["step_index"], 0)
        self.assertIn("workflow", extra0["extra_pnginfo"])
        self.assertIn("create_time", extra0)

        # Complete Step 0 -> advances to Step 1 (layer).
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(pid0)
        self.assertTrue(await self.runner.tick())

        self.assertEqual(len(self.server.prompt_queue.queue), 1)
        row1 = self.server.prompt_queue.queue[0]
        pid1 = row1[1]
        tl1 = json.loads(row1[2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl1.get("render_layer"), "l1")
        self.assertTrue(tl1.get("defer_full_video"))
        self.assertNotIn("unfreeze_ending", tl1)
        self.assertTrue(
            any(ev == "h3c-batch-updated" and payload.get("step_completed") is True and sid is None
                for ev, payload, sid in self.server.events)
        )

        # Complete Step 1 -> advances to Step 2 (bridge, defer_full_video=False).
        self.server.prompt_queue.start_prompt(pid1)
        self.server.prompt_queue.complete_prompt(pid1)
        self.assertTrue(await self.runner.tick())

        self.assertEqual(len(self.server.prompt_queue.queue), 1)
        row2 = self.server.prompt_queue.queue[0]
        pid2 = row2[1]
        tl2 = json.loads(row2[2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl2.get("render_bridge"), "b2")
        self.assertFalse(tl2.get("defer_full_video", False))

        # Complete Step 2 -> succeeded and graph_json/base_timeline_json pruned.
        self.server.prompt_queue.start_prompt(pid2)
        self.server.prompt_queue.complete_prompt(pid2)
        self.assertTrue(await self.runner.tick())

        raw = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(raw["state"], "succeeded")
        self.assertEqual(raw["completed_steps"], 3)
        self.assertIsNone(raw["current_prompt_id"])
        self.assertEqual(raw["graph_json"], "{}")
        self.assertEqual(raw["base_timeline_json"], "{}")
        self.assertEqual([s["state"] for s in raw["steps"]], ["succeeded", "succeeded", "succeeded"])

    async def test_unrendered_mode_resolves_lazily_and_finishes_early_when_zero_remain(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 10, "seed_mode": "randomize"},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 20, "seed_mode": "fixed"},
            ],
        }
        body = _make_batch_body(mode="unrendered", timeline_doc=tl)
        plans = iter([
            # Step 0 synchronous validation in create_batch
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ]},
            # Step 0 dispatch in tick()
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ]},
            # Step 1 dispatch in tick() -> 1 remains, so defer_full_video must be False
            {"ok": True, "steps": [
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ]},
            # Step 2 dispatch in tick() -> 0 remain, so mark slot 2 skipped and succeed
            {"ok": True, "steps": []},
        ])
        with mock.patch("h3_continuity.batch_plan.request", side_effect=lambda _body: next(plans)):
            batch, created = await self.runner.create_batch(body)
            self.assertTrue(created)
            self.assertEqual(batch["state"], "running")

            row0 = self.server.prompt_queue.queue[0]
            pid0 = row0[1]
            tl0 = json.loads(row0[2]["1"]["inputs"]["timeline"])
            self.assertEqual(tl0.get("render_box"), 1)
            self.assertTrue(tl0.get("defer_full_video"))
            self.assertNotEqual(tl0["boxes"][0]["seed"], 10)
            self.assertNotIn("unfreeze_ending", tl0)

            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())

            row1 = self.server.prompt_queue.queue[0]
            pid1 = row1[1]
            tl1 = json.loads(row1[2]["1"]["inputs"]["timeline"])
            self.assertEqual(tl1.get("render_box"), 2)
            self.assertFalse(tl1.get("defer_full_video", False))

            self.server.prompt_queue.start_prompt(pid1)
            self.server.prompt_queue.complete_prompt(pid1)
            self.assertTrue(await self.runner.tick())

        final = studio_batches.get_batch(batch["id"])
        self.assertEqual(final["state"], "succeeded")
        self.assertEqual(final["completed_steps"], 2)
        self.assertEqual([s["state"] for s in final["steps"]], ["succeeded", "succeeded", "skipped"])
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

    async def test_validation_failure_rolls_back_step_mutation_and_marks_failed(self):
        pid = "proj_rollback"
        seq = "seq_rollback"
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 11, "seed_mode": "fixed"},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 222, "seed_mode": "randomize"},
                {"id": "b3", "frames": 73, "cut": True, "prompt": "c3", "seed": 333, "seed_mode": "fixed"},
            ],
        }
        project_store.save_current(pid, title="Rollback", sequence=seq, timeline=tl)
        call_count = 0

        async def _flaky_validator(prompt_id, prompt, outputs):
            nonlocal call_count
            call_count += 1
            # Calls 1 & 2 validate Step 0 (create_batch + tick); call 3 validates Step 1.
            if call_count == 3:
                return (
                    False,
                    {"message": "Invalid input"},
                    [],
                    {
                        "9": {
                            "class_type": "KSampler",
                            "errors": [{"message": "Model missing", "details": "h3.safetensors"}],
                        }
                    },
                )
            return (True, None, list(outputs), {})

        runner = studio_batches.StudioBatchRunner(self.server, validator=_flaky_validator)
        self.addAsyncCleanup(runner.close)
        body = _make_batch_body(
            sequence=seq,
            project_id=pid,
            timeline_doc=tl,
            steps=[
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
                {"kind": "box", "id": "b3", "number": 3, "label": "Clip 3"},
            ],
        )
        batch, _ = await runner.create_batch(body)
        pid0 = self.server.prompt_queue.queue[0][1]
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(pid0)
        self.assertTrue(await runner.tick())

        final = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(final["state"], "paused")
        self.assertEqual(final["pause_reason"], "step_failed")
        self.assertEqual(final["current_index"], 1)
        self.assertIn("Model missing", final["error"]["message"])
        self.assertEqual(final["error"].get("node_id"), "9")
        self.assertEqual(final["error"].get("node_type"), "KSampler")
        self.assertEqual(final["error"].get("step_index"), 1)
        self.assertEqual(final["steps"][0]["state"], "succeeded")
        self.assertEqual(final["steps"][1]["state"], "failed")
        self.assertEqual(final["steps"][2]["state"], "pending")
        self.assertNotEqual(final["graph_json"], "{}")
        self.assertEqual(len(self.server.prompt_queue.queue), 0)
        # Saved project kept the original seed 222 because Step 1 rolled back before persisting.
        saved = project_store.load_current(pid)
        self.assertEqual(saved["timeline"]["boxes"][1]["seed"], 222)

    async def test_fifo_across_workflows_and_scoped_cancel_and_ad_hoc_interleaving_preserve_other_workflows(self):
        tl_a = {
            "version": 1,
            "prompt": "a",
            "boxes": [
                {"id": "a1", "frames": 73, "prompt": "a1", "seed": 1},
                {"id": "a2", "frames": 73, "cut": True, "prompt": "a2", "seed": 2},
            ],
        }
        tl_b = {
            "version": 1,
            "prompt": "b",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "b1", "seed": 3},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "b2", "seed": 4},
            ],
        }
        batch_a, _ = await self.runner.create_batch(
            _make_batch_body(
                sequence="seq_a",
                timeline_doc=tl_a,
                steps=[
                    {"kind": "box", "id": "a1", "number": 1, "label": "A1"},
                    {"kind": "box", "id": "a2", "number": 2, "label": "A2"},
                ],
            )
        )
        batch_b, _ = await self.runner.create_batch(
            _make_batch_body(
                sequence="seq_b",
                timeline_doc=tl_b,
                steps=[
                    {"kind": "box", "id": "b1", "number": 1, "label": "B1"},
                    {"kind": "box", "id": "b2", "number": 2, "label": "B2"},
                ],
            )
        )
        self.assertEqual(batch_a["state"], "running")
        self.assertEqual(batch_b["state"], "queued")
        self.assertIsNone(batch_b["current_prompt_id"])
        self.assertEqual(len(self.server.prompt_queue.queue), 1)
        pid_a0 = batch_a["current_prompt_id"]

        # External workflow C submits an ad-hoc prompt via PrimitiveString name linkage.
        adhoc_graph = {
            "10": {"class_type": "PrimitiveString", "inputs": {"value": "seq_c"}},
            "11": {"class_type": "H3C_Timeline", "inputs": {"name": ["10", 0], "timeline": "{}"}},
        }
        self.server.prompt_queue.put((99, "adhoc-1", adhoc_graph, {}, ["11"], {}))

        self.assertEqual(
            studio_batches.active_sequence_prompts(self.server, "seq_c"),
            ["adhoc-1"],
        )
        # Excluding batch_a's prompt keeps seq_a's sequence_prompts empty.
        self.assertEqual(
            studio_batches.active_sequence_prompts(self.server, "seq_a", exclude_ids=(pid_a0,)),
            [],
        )

        # Cancel Batch A -> only Batch A's prompt removed; adhoc-1 stays untouched.
        cancelled_a = await self.runner.cancel_batch(batch_a["id"])
        self.assertEqual(cancelled_a["state"], "cancelled")
        self.assertIn(pid_a0, self.server.prompt_queue.deleted_ids)
        self.assertNotIn("adhoc-1", self.server.prompt_queue.deleted_ids)
        self.assertEqual([r[1] for r in self.server.prompt_queue.queue], ["adhoc-1"])

        # Next tick promotes Batch B to running while keeping adhoc-1 ahead in queue.
        self.assertTrue(await self.runner.tick())
        updated_b = studio_batches.get_batch(batch_b["id"])
        self.assertEqual(updated_b["state"], "running")
        self.assertIsNotNone(updated_b["current_prompt_id"])
        self.assertEqual(
            [r[1] for r in self.server.prompt_queue.queue],
            ["adhoc-1", updated_b["current_prompt_id"]],
        )

    async def test_graceful_pause_vs_immediate_pause_and_resume_refreshes_project_and_rejects_deleted_or_frozen_step(self):
        pid = "proj_pause"
        seq = "seq_pause"
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "original c2", "seed": 2},
            ],
        }
        project_store.save_current(pid, title="Pause", sequence=seq, timeline=tl)
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]

        # Graceful pause: Step 0 runs to completion, then pauses at current_index=1 without submitting Step 1.
        batch, _ = await self.runner.create_batch(
            _make_batch_body(sequence=seq, project_id=pid, timeline_doc=tl, steps=steps)
        )
        pid0 = batch["current_prompt_id"]
        self.server.prompt_queue.start_prompt(pid0)
        pausing = await self.runner.pause_batch(batch["id"], immediate=False)
        self.assertEqual(pausing["state"], "running")
        self.assertTrue(pausing["pause_requested"])
        self.assertEqual(self.server.prompt_queue.interrupted_ids, [])

        self.server.prompt_queue.complete_prompt(pid0)
        self.assertTrue(await self.runner.tick())
        paused = studio_batches.get_batch(batch["id"])
        self.assertEqual(paused["state"], "paused")
        self.assertEqual(paused["current_index"], 1)
        self.assertEqual(paused["completed_steps"], 1)
        self.assertEqual(paused["pause_reason"], "user_paused")
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # While paused, user freezes Step 1 -> resume raises 409 naming Clip 2 and keeps batch paused.
        frozen_tl = copy.deepcopy(tl)
        frozen_tl["boxes"][1]["freeze"] = {"frames": 24, "source_take": "t1"}
        project_store.save_current(pid, title="Pause", sequence=seq, timeline=frozen_tl)
        with self.assertRaises(studio_batches.BatchError) as ctx:
            await self.runner.resume_batch(batch["id"])
        self.assertEqual(ctx.exception.status, 409)
        self.assertIn("Clip 2", str(ctx.exception))
        self.assertEqual(studio_batches.get_batch(batch["id"])["state"], "paused")

        # Unfreeze and edit Step 1 prompt -> resume refreshes base_timeline_json and submits edited prompt.
        edited_tl = copy.deepcopy(tl)
        edited_tl["boxes"][1]["prompt"] = "edited while paused"
        project_store.save_current(pid, title="Pause", sequence=seq, timeline=edited_tl)
        resumed = await self.runner.resume_batch(batch["id"])
        self.assertEqual(resumed["state"], "queued")
        self.assertTrue(await self.runner.tick())
        row1 = self.server.prompt_queue.queue[0]
        tl1 = json.loads(row1[2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl1["boxes"][1]["prompt"], "edited while paused")
        await self.runner.cancel_batch(batch["id"])

        # Immediate pause: interrupts running Step 0 and pauses at current_index=0.
        batch2, _ = await self.runner.create_batch(
            _make_batch_body(sequence=seq, project_id=pid, timeline_doc=tl, steps=steps)
        )
        pid_b2 = batch2["current_prompt_id"]
        self.server.prompt_queue.start_prompt(pid_b2)
        await self.runner.pause_batch(batch2["id"], immediate=True)
        self.assertIn(pid_b2, self.server.prompt_queue.interrupted_ids)
        self.assertTrue(await self.runner.tick())
        paused2 = studio_batches.get_batch(batch2["id"])
        self.assertEqual(paused2["state"], "paused")
        self.assertEqual(paused2["current_index"], 0)
        self.assertEqual(paused2["steps"][0]["state"], "pending")
        self.assertIsNone(paused2["current_prompt_id"])

    async def test_startup_recovery_pauses_without_auto_submitting_and_resumes_at_current_step(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        body_a = _make_batch_body(
            sequence="seq_rec_a",
            timeline_doc=tl,
            steps=[
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            ],
        )
        running_row, _ = studio_batches.insert_batch(
            {
                "sequence": "seq_rec_a",
                "state": "running",
                "mode": "steps",
                "timeline_node": "1",
                "context_frames": 39,
                "current_index": 1,
                "completed_steps": 1,
                "current_prompt_id": "old-pid",
                "steps": [
                    {"index": 0, "kind": "box", "id": "b1", "number": 1, "label": "Clip 1",
                     "state": "succeeded", "prompt_id": "done-pid", "error": None, "defer_full_video": True},
                    {"index": 1, "kind": "box", "id": "b2", "number": 2, "label": "Clip 2",
                     "state": "running", "prompt_id": "old-pid", "error": None, "defer_full_video": False},
                ],
                "graph": {"prompt": body_a["prompt"], "outputs": ["2"], "workflow": {}},
                "base_timeline": tl,
            }
        )
        queued_row, _ = studio_batches.insert_batch(
            _sample_record(sequence="seq_rec_b", state="queued", mode="steps")
        )

        fresh_runner = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
        await fresh_runner.recover_on_startup()
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        rec_a = studio_batches.get_batch(running_row["id"])
        self.assertEqual(rec_a["state"], "paused")
        self.assertEqual(rec_a["pause_reason"], "server_restarted")
        self.assertIsNone(rec_a["current_prompt_id"])
        self.assertEqual(rec_a["current_index"], 1)
        self.assertEqual(rec_a["steps"][1]["state"], "pending")
        self.assertIsNone(rec_a["steps"][1]["prompt_id"])

        rec_b = studio_batches.get_batch(queued_row["id"])
        self.assertEqual(rec_b["state"], "paused")
        self.assertEqual(rec_b["pause_reason"], "server_restarted")

        await fresh_runner.resume_batch(running_row["id"])
        self.assertTrue(await fresh_runner.tick())
        self.assertEqual(len(self.server.prompt_queue.queue), 1)
        tl_resumed = json.loads(self.server.prompt_queue.queue[0][2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl_resumed.get("render_box"), 2)

    async def test_missing_from_queue_requires_two_strikes_before_cancelling(self):
        batch, _ = await self.runner.create_batch(_make_batch_body())
        pid0 = batch["current_prompt_id"]
        # Remove directly without placing into history.
        self.server.prompt_queue.delete_queue_item(lambda row: row[1] == pid0)

        self.assertFalse(await self.runner.tick())
        self.assertEqual(studio_batches.get_batch(batch["id"])["state"], "running")

        self.assertTrue(await self.runner.tick())
        after = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(after["state"], "paused")
        self.assertEqual(after["pause_reason"], "step_interrupted")
        self.assertEqual(after["error"]["code"], "removed_from_queue")
        self.assertEqual(after["steps"][0]["state"], "failed")
        self.assertNotEqual(after["graph_json"], "{}")

    async def test_http_routes_end_to_end(self):
        fake_server_mod = types.ModuleType("server")
        fake_prompt_server = types.SimpleNamespace(instance=self.server)
        fake_server_mod.PromptServer = fake_prompt_server
        # Attach our test runner with fake validator onto the fake server instance.
        self.server._h3c_studio_batches = self.runner

        with (
            mock.patch.dict(sys.modules, {"server": fake_server_mod}),
            mock.patch("h3_continuity.timeline_api.routes.register"),
            mock.patch("h3_continuity.agent_api.routes.register"),
            mock.patch("h3_continuity.story_vram.register_prompt_hook"),
        ):
            self.assertTrue(routes.register())
            app = web.Application()
            app.add_routes(self.server.routes)
            async with TestClient(TestServer(app)) as client:
                body = _make_batch_body(sequence="seq_http")
                # Create (201) with Idempotency-Key header.
                resp = await client.post(
                    "/h3c/timeline/batches",
                    json=body,
                    headers={"Idempotency-Key": "http-rk-1"},
                )
                self.assertEqual(resp.status, 201)
                data = await resp.json()
                self.assertTrue(data["ok"])
                batch_id = data["batch"]["id"]
                self.assertEqual(data["batch"]["state"], "running")

                # Replay with same Idempotency-Key header -> 200.
                replay = await client.post(
                    "/h3c/timeline/batches",
                    json=body,
                    headers={"Idempotency-Key": "http-rk-1"},
                )
                self.assertEqual(replay.status, 200)
                replay_data = await replay.json()
                self.assertEqual(replay_data["batch"]["id"], batch_id)

                # Whitespace-only body request_key must not mask Idempotency-Key header.
                ws_replay = await client.post(
                    "/h3c/timeline/batches",
                    json={**body, "request_key": "   "},
                    headers={"Idempotency-Key": "http-rk-1"},
                )
                self.assertEqual(ws_replay.status, 200)
                self.assertEqual((await ws_replay.json())["batch"]["id"], batch_id)

                # Different request without matching key on same active sequence -> 409 with top-level batch.
                conflict = await client.post("/h3c/timeline/batches", json=body)
                self.assertEqual(conflict.status, 409)
                conflict_data = await conflict.json()
                self.assertEqual(conflict_data["code"], "sequence_batch_active")
                self.assertEqual(conflict_data["batch"]["id"], batch_id)

                # List & Get.
                listed = await client.get("/h3c/timeline/batches?sequence=seq_http")
                self.assertEqual(listed.status, 200)
                listed_data = await listed.json()
                self.assertTrue(listed_data["ok"])
                self.assertEqual(listed_data["active_batch_id"], batch_id)
                self.assertEqual(listed_data["sequence_prompts"], [])

                fetched = await client.get(f"/h3c/timeline/batches/{batch_id}")
                self.assertEqual(fetched.status, 200)
                self.assertEqual((await fetched.json())["batch"]["id"], batch_id)

                # 404 unknown id.
                missing = await client.get("/h3c/timeline/batches/does-not-exist")
                self.assertEqual(missing.status, 404)

                # Pause -> Resume -> Cancel.
                paused = await client.post(f"/h3c/timeline/batches/{batch_id}/pause", json={"immediate": False})
                self.assertEqual(paused.status, 200)
                self.assertEqual((await paused.json())["batch"]["state"], "paused")

                resumed = await client.post(f"/h3c/timeline/batches/{batch_id}/resume")
                self.assertEqual(resumed.status, 200)
                self.assertEqual((await resumed.json())["batch"]["state"], "queued")

                cancelled = await client.post(f"/h3c/timeline/batches/{batch_id}/cancel")
                self.assertEqual(cancelled.status, 200)
                self.assertEqual((await cancelled.json())["batch"]["state"], "cancelled")

                # 422 validation failure on a fresh sequence.
                async def _reject(prompt_id, prompt, outputs):
                    return (False, {"message": "Bad graph"}, [], {})

                self.runner._validator = _reject
                bad_resp = await client.post(
                    "/h3c/timeline/batches",
                    json=_make_batch_body(sequence="seq_bad"),
                )
                self.assertEqual(bad_resp.status, 422)
                bad_data = await bad_resp.json()
                self.assertFalse(bad_data["ok"])
                self.assertEqual(bad_data["code"], "validation_failed")
                self.assertIsInstance(bad_data["error"], str)
                self.assertIn("Bad graph", bad_data["error"])
                self.assertEqual(bad_data["diagnostics"]["step_index"], 0)

    async def test_validation_suppresses_story_vram_hook_without_bypassing_admission(self):
        from h3_continuity import vram_fit
        from h3_continuity.timeline_api import native_queue

        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = types.SimpleNamespace(instance=self.server)
        fake_nodes_mod = types.ModuleType("nodes")
        fake_nodes_mod.NODE_CLASS_MAPPINGS = {story_vram.RELEASE: object}
        resident = story_vram.ResidentLLM(
            base_url="http://127.0.0.1:11434",
            model="qwen-test",
            key=None,
            host="127.0.0.1:11434",
            marked_at=0.0,
        )
        internal_flags = []
        reject_admission = False

        def _combined_hook(json_data):
            internal_flags.append(native_queue._internal_validation.get())
            if reject_admission:
                out = copy.deepcopy(json_data)
                out["prompt"] = {}
                return out
            return story_vram.on_prompt_handler(json_data)

        self.server.on_prompt_hook = _combined_hook
        estimate = vram_fit.PromptVramEstimate(
            needs_gpu=True,
            is_video=True,
            peak_stage_bytes=4 * 1024**3,
            unknown=False,
            reason="test",
        )
        story_vram.RELEASES.clear()
        self.addCleanup(story_vram.RELEASES.clear)

        with (
            mock.patch.dict(sys.modules, {"server": fake_server_mod, "nodes": fake_nodes_mod}),
            mock.patch("h3_continuity.story_vram.get_resident", return_value=resident),
            mock.patch("h3_continuity.vram_fit.estimate_prompt_vram", return_value=estimate),
            mock.patch("h3_continuity.vram_fit.should_unload_local_llm", return_value=(True, "test")),
        ):
            # 1) Failing validation enqueues zero orphaned release gates and never bypasses admission.
            async def _reject(prompt_id, prompt, outputs):
                return (False, {"message": "bad"}, [], {})

            self.runner._validator = _reject
            with self.assertRaises(studio_batches.BatchError) as ctx:
                await self.runner.create_batch(_make_batch_body(sequence="seq_vram_bad"))
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(len(self.server.prompt_queue.queue), 0)
            self.assertEqual(len(story_vram.RELEASES), 0)
            self.assertEqual(internal_flags, [False])

            # 2) Passing create_batch enqueues EXACTLY 1 gate for the real submitted prompt_id (none from Step 0 validation).
            self.runner._validator = self.validator
            batch, created = await self.runner.create_batch(_make_batch_body(sequence="seq_vram_ok"))
            self.assertTrue(created)
            self.assertEqual(batch["state"], "running")
            self.assertEqual(len(self.server.prompt_queue.queue), 2)
            gate_rows = [
                row for row in self.server.prompt_queue.queue
                if any(isinstance(n, dict) and n.get("class_type") == story_vram.RELEASE for n in row[2].values())
            ]
            step_rows = [
                row for row in self.server.prompt_queue.queue
                if not any(isinstance(n, dict) and n.get("class_type") == story_vram.RELEASE for n in row[2].values())
            ]
            self.assertEqual(len(gate_rows), 1)
            self.assertEqual(len(step_rows), 1)
            self.assertEqual(step_rows[0][1], batch["current_prompt_id"])
            self.assertEqual(len(story_vram.RELEASES), 1)
            rel_req = next(iter(story_vram.RELEASES.values()))
            self.assertEqual(rel_req.target_prompt_id, batch["current_prompt_id"])
            self.assertTrue(all(flag is False for flag in internal_flags))

            # 3) Managed-API-style admission rejection still triggers because _internal_validation stays False.
            reject_admission = True
            with self.assertRaises(studio_batches.BatchError) as adm_ctx:
                await self.runner.create_batch(_make_batch_body(sequence="seq_vram_managed"))
            self.assertEqual(adm_ctx.exception.code, "prompt_rejected")
            self.assertEqual(len(self.server.prompt_queue.queue), 2)
            self.assertTrue(all(flag is False for flag in internal_flags))

    async def test_graceful_pause_during_final_step_succeeds_and_prunes(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]
        batch, _ = await self.runner.create_batch(
            _make_batch_body(sequence="seq_final_pause", timeline_doc=tl, steps=steps)
        )
        pid0 = batch["current_prompt_id"]
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(pid0)
        self.assertTrue(await self.runner.tick())

        step1_batch = studio_batches.get_batch(batch["id"])
        pid1 = step1_batch["current_prompt_id"]
        self.assertEqual(step1_batch["current_index"], 1)
        self.server.prompt_queue.start_prompt(pid1)

        pausing = await self.runner.pause_batch(batch["id"], immediate=False)
        self.assertEqual(pausing["state"], "running")
        self.assertTrue(pausing["pause_requested"])

        self.server.prompt_queue.complete_prompt(pid1)
        self.assertTrue(await self.runner.tick())

        final = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(final["state"], "succeeded")
        self.assertEqual(final["completed_steps"], 2)
        self.assertEqual(final["current_index"], 2)
        self.assertFalse(final["pause_requested"])
        self.assertEqual(final["pause_reason"], "")
        self.assertIsNone(final["current_prompt_id"])
        self.assertEqual(final["graph_json"], "{}")
        self.assertEqual(final["base_timeline_json"], "{}")

    async def test_linked_context_frames_resolves_upstream_node_and_preserves_zero(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
            ],
        }
        # 1) Linked PrimitiveInt(24) with body context_frames=None resolves to 24 (never node ID 10 or 39),
        # passes settings.context_frames=None to batch_plan.request(), and passes context_frames=24 to prepare_batch_step().
        body = _make_batch_body(sequence="seq_linked_ctx", mode="unrendered", timeline_doc=tl, steps=[{"kind": "next", "label": "Run 1"}])
        body["context_frames"] = None
        body["prompt"]["1"]["inputs"]["context_frames"] = ["10", 0]
        body["prompt"]["10"] = {"class_type": "PrimitiveInt", "inputs": {"value": 24}}

        bp_seen = []
        prep_seen = []
        orig_prepare = studio_batches.prepare_batch_step

        def fake_bp(plan_body):
            bp_seen.append(copy.deepcopy(plan_body))
            return {"ok": True, "steps": [{"kind": "box", "id": "b1", "number": 1, "role": "unrendered"}]}

        def spy_prepare(*args, **kwargs):
            prep_seen.append(kwargs.get("context_frames"))
            return orig_prepare(*args, **kwargs)

        with (
            mock.patch("h3_continuity.batch_plan.request", side_effect=fake_bp),
            mock.patch("h3_continuity.studio_batches.prepare_batch_step", side_effect=spy_prepare),
        ):
            batch, created = await self.runner.create_batch(body)

        self.assertTrue(created)
        self.assertEqual(batch["context_frames"], 24)
        self.assertGreaterEqual(len(bp_seen), 1)
        self.assertIsNone(bp_seen[0]["settings"]["context_frames"], "linked context_frames must stay None so batch_plan resolves live")
        self.assertTrue(all(ctx == 24 for ctx in prep_seen), f"expected all prepare_batch_step calls to see 24, got {prep_seen}")

        # 2) Linked STATIC_VALUES config node (e.g. OrreryRenderConfig) returning "22" resolves to 22.
        class _FakeConfigNode:
            @staticmethod
            def STATIC_VALUES(**_kwargs):
                return {0: "22"}

        fake_nodes = types.SimpleNamespace(NODE_CLASS_MAPPINGS={"OrreryRenderConfig": _FakeConfigNode})
        body_cfg = _make_batch_body(sequence="seq_cfg_ctx", mode="unrendered", timeline_doc=tl, steps=[{"kind": "next", "label": "Run 1"}])
        body_cfg.pop("context_frames", None)
        body_cfg["prompt"]["1"]["inputs"]["context_frames"] = ["10", 0]
        body_cfg["prompt"]["10"] = {"class_type": "OrreryRenderConfig", "inputs": {}}
        with (
            mock.patch.dict(sys.modules, {"nodes": fake_nodes}),
            mock.patch("h3_continuity.batch_plan.request", side_effect=fake_bp),
        ):
            cfg_batch, _ = await self.runner.create_batch(body_cfg)
        self.assertEqual(cfg_batch["context_frames"], 22)

        # 3) Explicit literal context_frames=0 survives create_batch -> public_summary -> prepare_batch_step.
        prep_zero = []
        body_zero = _make_batch_body(sequence="seq_zero_ctx", context_frames=0, timeline_doc=tl, steps=[{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"}])
        with mock.patch("h3_continuity.studio_batches.prepare_batch_step", side_effect=lambda *a, **kw: (prep_zero.append(kw.get("context_frames")), orig_prepare(*a, **kw))[1]):
            zero_batch, _ = await self.runner.create_batch(body_zero)
        self.assertEqual(zero_batch["context_frames"], 0)
        self.assertEqual(studio_batches.get_batch(zero_batch["id"])["context_frames"], 0)
        self.assertTrue(all(ctx == 0 for ctx in prep_zero), f"expected prepare_batch_step to see 0, got {prep_zero}")

    async def test_keep_seeds_preserves_randomized_box_and_layer_seeds_for_second_pass(self):
        tl = {
            "version": 1,
            "prompt": "second pass",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 73,
                    "prompt": "c1",
                    "seed": 777,
                    "seed_mode": "randomize",
                    "layers": [{"id": "l1", "prompt": "alt", "seed": 888, "seed_mode": "randomize"}],
                },
                {
                    "id": "b2",
                    "frames": 73,
                    "cut": True,
                    "prompt": "c2",
                    "seed": None,
                    "seed_mode": "randomize",
                },
            ],
        }
        # Direct prepare_batch_step honors step keep_seed=True without rolling existing randomized seeds.
        prep_b1 = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1, "keep_seed": True},
            next_seed=lambda: 9999,
        )
        self.assertEqual(prep_b1["timeline"]["boxes"][0]["seed"], 777)
        self.assertFalse(prep_b1["changed"])
        self.assertIsNone(prep_b1["mutation"])

        prep_l1 = studio_batches.prepare_batch_step(
            tl,
            {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "keep_seed": True},
            next_seed=lambda: 9999,
        )
        self.assertEqual(prep_l1["timeline"]["boxes"][0]["layers"][0]["seed"], 888)
        self.assertFalse(prep_l1["changed"])
        self.assertIsNone(prep_l1["mutation"])

        # Missing seed still rolls even when keep_seed=True so execution never receives seed=None.
        prep_b2 = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b2", "number": 2, "keep_seed": True},
            next_seed=lambda: 12345,
        )
        self.assertEqual(prep_b2["timeline"]["boxes"][1]["seed"], 12345)
        self.assertTrue(prep_b2["changed"])

        # Runner create_batch with top-level keep_seeds=True stamps keep_seed on steps and preserves seeds on enqueue.
        batch_tl = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "second pass",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 73,
                    "prompt": "c1",
                    "seed": 777,
                    "seed_mode": "randomize",
                    "layers": [{"id": "l1", "prompt": "alt", "seed": 888}],
                    "switch": {"start": "b1", "fade": 0, "cuts": [{"at": 36, "to": "l1"}]},
                },
                {
                    "id": "b2",
                    "frames": 73,
                    "cut": True,
                    "prompt": "c2",
                    "seed": None,
                    "seed_mode": "randomize",
                },
            ],
        }
        body = _make_batch_body(
            sequence="seq_keep_seeds",
            timeline_doc=batch_tl,
            steps=[
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "label": "Clip 1 · A"},
            ],
        )
        body["keep_seeds"] = True
        batch, created = await self.runner.create_batch(body)
        self.assertTrue(created)
        self.assertTrue(batch["steps"][0].get("keep_seed"))
        self.assertTrue(batch["steps"][1].get("keep_seed"))

        row0 = self.server.prompt_queue.queue[0]
        tl0 = json.loads(row0[2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl0["boxes"][0]["seed"], 777)

        # Invalid non-boolean keep_seeds raises 400.
        bad_body = _make_batch_body(
            sequence="seq_keep_seeds_bad",
            timeline_doc=tl,
            steps=[{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"}],
        )
        bad_body["keep_seeds"] = "true"
        with self.assertRaises(studio_batches.BatchError) as ctx:
            await self.runner.create_batch(bad_body)
        self.assertEqual(ctx.exception.status, 400)

    async def test_unrendered_keep_seeds_preserves_randomized_box_and_layer_seeds(self):
        tl = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "unrendered keep seeds",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 73,
                    "prompt": "c1",
                    "seed": 777,
                    "seed_mode": "randomize",
                    "layers": [
                        {"id": "l1", "prompt": "alt", "seed": 888, "seed_mode": "randomize"},
                    ],
                    "switch": {"start": "b1", "fade": 0, "cuts": [{"at": 36, "to": "l1"}]},
                },
                {
                    "id": "b2",
                    "frames": 73,
                    "cut": True,
                    "prompt": "c2",
                    "seed": None,
                    "seed_mode": "randomize",
                },
            ],
        }

        body = _make_batch_body(
            sequence="seq_unrendered_keep_seeds",
            mode="unrendered",
            timeline_doc=tl,
            steps=[
                {"kind": "next", "label": "Run 1"},
                {"kind": "next", "label": "Run 2"},
                {"kind": "next", "label": "Run 3"},
            ],
        )
        body["keep_seeds"] = True

        # Verify _normalize_create_payload preserves keep_seeds and stamps keep_seed on each next step.
        normalized = studio_batches._normalize_create_payload(body)
        self.assertTrue(normalized["keep_seeds"])
        self.assertTrue(all(s.get("keep_seed") is True for s in normalized["steps"]))

        plans = iter([
            # create_batch preflight
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ]},
            # Step 0 dispatch (randomized box b1)
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ]},
            # Step 1 dispatch after pause/resume (randomized layer l1)
            {"ok": True, "steps": [
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ]},
            # Step 2 dispatch (randomized box b2 with seed=None -> must still roll a seed)
            {"ok": True, "steps": [
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ]},
        ])
        orig_prepare = studio_batches.prepare_batch_step
        seen_keep_seeds = []

        def spy_prepare(*args, **kwargs):
            seen_keep_seeds.append(kwargs.get("keep_seeds"))
            return orig_prepare(*args, **kwargs)

        with (
            mock.patch("h3_continuity.batch_plan.request", side_effect=lambda _body: next(plans)),
            mock.patch("h3_continuity.studio_batches.prepare_batch_step", side_effect=spy_prepare),
        ):
            batch, created = await self.runner.create_batch(body)
            self.assertTrue(created)
            self.assertEqual(batch["state"], "running")
            self.assertTrue(all(s.get("keep_seed") is True for s in batch["steps"]))
            # Both preflight and step 0 dispatch saw keep_seeds=True.
            self.assertEqual(seen_keep_seeds, [True, True])

            row0 = self.server.prompt_queue.queue[0]
            pid0 = row0[1]
            tl0 = json.loads(row0[2]["1"]["inputs"]["timeline"])
            self.assertEqual(tl0.get("render_box"), 1)
            self.assertEqual(tl0["boxes"][0]["seed"], 777)

            # Request pause after current step, complete step 0, and verify paused state.
            self.server.prompt_queue.start_prompt(pid0)
            await self.runner.pause_batch(batch["id"], immediate=False)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())

            paused = studio_batches.get_batch(batch["id"])
            self.assertEqual(paused["state"], "paused")
            self.assertTrue(paused["steps"][0].get("keep_seed"))
            self.assertTrue(paused["steps"][1].get("keep_seed"))
            self.assertTrue(paused["steps"][2].get("keep_seed"))

            # Resume via a fresh runner (simulating restart) and verify layer seed is preserved.
            fresh_runner = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
            await fresh_runner.resume_batch(batch["id"])
            self.assertTrue(await fresh_runner.tick())

            row1 = self.server.prompt_queue.queue[0]
            pid1 = row1[1]
            tl1 = json.loads(row1[2]["1"]["inputs"]["timeline"])
            self.assertEqual(tl1.get("render_layer"), "l1")
            self.assertEqual(tl1["boxes"][0]["layers"][0]["seed"], 888)
            self.assertEqual(seen_keep_seeds, [True, True, True])

            # Complete step 1 and verify step 2 (seed=None) still rolls a non-None seed.
            self.server.prompt_queue.start_prompt(pid1)
            self.server.prompt_queue.complete_prompt(pid1)
            self.assertTrue(await fresh_runner.tick())

            row2 = self.server.prompt_queue.queue[0]
            pid2 = row2[1]
            tl2 = json.loads(row2[2]["1"]["inputs"]["timeline"])
            self.assertEqual(tl2.get("render_box"), 2)
            self.assertIsInstance(tl2["boxes"][1]["seed"], int)
            self.assertEqual(seen_keep_seeds, [True, True, True, True])

            self.server.prompt_queue.start_prompt(pid2)
            self.server.prompt_queue.complete_prompt(pid2)
            self.assertTrue(await fresh_runner.tick())

        final = studio_batches.get_batch(batch["id"])
        self.assertEqual(final["state"], "succeeded")
        self.assertTrue(all(s.get("keep_seed") is True for s in final["steps"]))

        # With keep_seeds=False, unrendered mode rolls new seeds for randomized clips and layers.
        body_roll = _make_batch_body(
            sequence="seq_unrendered_roll_seeds",
            mode="unrendered",
            timeline_doc=tl,
            steps=[
                {"kind": "next", "label": "Run 1"},
                {"kind": "next", "label": "Run 2"},
            ],
        )
        body_roll["keep_seeds"] = False
        roll_plans = iter([
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "role": "unrendered"},
            ]},
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "role": "unrendered"},
            ]},
            {"ok": True, "steps": [
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "role": "unrendered"},
            ]},
        ])
        with mock.patch("h3_continuity.batch_plan.request", side_effect=lambda _body: next(roll_plans)):
            roll_batch, _ = await self.runner.create_batch(body_roll)
            self.assertFalse(any(s.get("keep_seed") for s in roll_batch["steps"]))

            r0 = self.server.prompt_queue.queue[0]
            r0_tl = json.loads(r0[2]["1"]["inputs"]["timeline"])
            self.assertNotEqual(r0_tl["boxes"][0]["seed"], 777)

            self.server.prompt_queue.start_prompt(r0[1])
            self.server.prompt_queue.complete_prompt(r0[1])
            self.assertTrue(await self.runner.tick())

            r1 = self.server.prompt_queue.queue[0]
            r1_tl = json.loads(r1[2]["1"]["inputs"]["timeline"])
            self.assertNotEqual(r1_tl["boxes"][0]["layers"][0]["seed"], 888)

            self.server.prompt_queue.start_prompt(r1[1])
            self.server.prompt_queue.complete_prompt(r1[1])
            self.assertTrue(await self.runner.tick())

        # Per-step keep_seed=True works even when top-level keep_seeds is omitted.
        body_per_step = _make_batch_body(
            sequence="seq_unrendered_per_step_keep",
            mode="unrendered",
            timeline_doc=tl,
            steps=[{"kind": "next", "label": "Run 1", "keep_seed": True}],
        )
        per_step_plans = iter([
            {"ok": True, "steps": [{"kind": "box", "id": "b1", "number": 1, "role": "unrendered"}]},
            {"ok": True, "steps": [{"kind": "box", "id": "b1", "number": 1, "role": "unrendered"}]},
        ])
        with mock.patch("h3_continuity.batch_plan.request", side_effect=lambda _body: next(per_step_plans)):
            ps_batch, _ = await self.runner.create_batch(body_per_step)
            self.assertTrue(ps_batch["steps"][0].get("keep_seed"))
            ps_row = self.server.prompt_queue.queue[0]
            ps_tl = json.loads(ps_row[2]["1"]["inputs"]["timeline"])
            self.assertEqual(ps_tl["boxes"][0]["seed"], 777)

        # Invalid non-boolean per-step keep_seed on unrendered batch raises 400.
        bad_step_body = _make_batch_body(
            sequence="seq_unrendered_bad_step_keep",
            mode="unrendered",
            timeline_doc=tl,
            steps=[{"kind": "next", "label": "Run 1", "keep_seed": "yes"}],
        )
        with self.assertRaises(studio_batches.BatchError) as ctx:
            await self.runner.create_batch(bad_step_body)
        self.assertEqual(ctx.exception.status, 400)

    def test_commit_clip_edits_resolves_tracks_overlap_when_short_trimmed_clip_snaps_up(self):
        from h3_continuity import tracks as track_rules

        tl = {
            "version": 1,
            "requires": [track_rules.FEATURE, "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 107, "trim_out": 10, "cut": True, "prompt": "Short", "seed": 1},
                {"id": "b2", "track": "v1", "start": 10, "frames": 102, "cut": False, "prompt": "Next", "seed": 2},
                {"id": "b3", "track": "v1", "start": 112, "frames": 102, "cut": False, "prompt": "Third", "seed": 3},
            ],
        }
        prep = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
            next_seed=lambda: 99,
        )
        out_tl = prep["timeline"]
        self.assertEqual(out_tl["boxes"][0]["frames"], 22)
        self.assertEqual(out_tl["boxes"][1]["start"], 22)
        self.assertEqual(out_tl["boxes"][2]["start"], 124)
        self.assertEqual(prep["mutation"]["box_starts"], {"b2": 22, "b3": 124})
        track_rules.validate_data(out_tl)

        # Write-back persists shifted downstream starts, keeps exact continuation adjacency,
        # and preserves concurrent edits to unrelated fields.
        pid = "proj_track_shift"
        seq = "seq_track_shift"
        project_store.save_current(pid, title="Track Shift", sequence=seq, timeline=tl)
        edited_tl = copy.deepcopy(tl)
        edited_tl["boxes"][1]["prompt"] = "Next edited by user"
        project_store.save_current(pid, title="Track Shift", sequence=seq, timeline=edited_tl, expected_revision=1)

        self.assertTrue(studio_batches.merge_step_mutation_to_project(pid, seq, prep["mutation"]))
        saved = project_store.load_current(pid)["timeline"]
        self.assertEqual(saved["boxes"][0]["frames"], 22)
        self.assertNotIn("trim_out", saved["boxes"][0])
        self.assertEqual(saved["boxes"][1]["start"], 22)
        self.assertEqual(saved["boxes"][1]["prompt"], "Next edited by user")
        self.assertEqual(saved["boxes"][2]["start"], 124)
        track_rules.validate_data(saved)
        self.assertEqual(studio_batches._tracks_previous_index(saved, 1, adjacent=True), 0)
        self.assertEqual(studio_batches._tracks_following_index(saved, 0), 1)
        self.assertEqual(studio_batches._tracks_following_index(saved, 1), 2)

    def test_prepare_batch_step_rebases_spatial_mask_keyframes_and_matches_js(self):
        import shutil
        import subprocess
        from h3_continuity import patches

        base_file = {"filename": "mask_base.png", "subfolder": "h3_previews", "type": "output"}
        override_file = {"filename": "mask_override.png", "subfolder": "h3_previews", "type": "output"}
        orig_mask = {
            "file": base_file,
            "feather_px": 8,
            "dilation_px": 4,
            "invert": False,
            "keyframes": [
                {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": override_file},
                {"frame": 25, "tx": 15, "ty": -6, "sx": 1.2, "sy": 0.9, "rot_deg": 12},
                {"frame": 50, "tx": 40, "ty": -16, "sx": 1.6, "sy": 0.7, "rot_deg": 32},
            ],
        }
        tl = {
            "version": 1,
            "prompt": "global",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 73,
                    "prompt": "clip 1",
                    "seed": 42,
                    "seed_mode": "fixed",
                    "trim_in": 12,
                    "trim_out": 47,
                    "patches": [
                        {
                            "id": "p_masked",
                            "kind": "ai_chunk",
                            "in_frame": 10,
                            "out_frame": 55,
                            "prompt": "masked edit",
                            "seed": 1,
                            "spatial_mask": copy.deepcopy(orig_mask),
                        },
                        {
                            "id": "p_plain",
                            "kind": "ai_chunk",
                            "in_frame": 15,
                            "out_frame": 30,
                            "prompt": "plain edit",
                            "seed": 2,
                        },
                    ],
                }
            ],
        }

        prep = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
        )
        rebased_box = prep["timeline"]["boxes"][0]
        self.assertEqual(rebased_box["frames"], 35)
        self.assertNotIn("trim_in", rebased_box)
        self.assertNotIn("trim_out", rebased_box)

        # Must pass Python parse_patches validation (no out-of-bounds spatial_mask keyframes)
        parsed = patches.parse_patches(rebased_box, rendered_frames=rebased_box["frames"])
        self.assertEqual(len(parsed), 2)
        self.assertIsNone(parsed[1]["spatial_mask"])

        rebased_patch = rebased_box["patches"][0]
        self.assertEqual((rebased_patch["in_frame"], rebased_patch["out_frame"]), (0, 35))
        rebased_sm = rebased_patch["spatial_mask"]
        self.assertEqual([kf["frame"] for kf in rebased_sm["keyframes"]], [0, 13, 34])

        # Visual alignment: every frame f in [0, 35) resolves identically to orig_mask at f + 12
        for f in range(0, 35):
            exp = patches.resolve_spatial_mask_at_frame(orig_mask, f + 12)
            act = patches.resolve_spatial_mask_at_frame(rebased_sm, f)
            self.assertEqual(act["file"], exp["file"])
            for k in ("tx", "ty", "sx", "sy", "rot_deg"):
                self.assertAlmostEqual(act[k], exp[k], places=6)

        # Parity with web/h3c_timeline_model.mjs commitClipEditsForRender
        node = shutil.which("node")
        if node:
            repo_root = Path(__file__).resolve().parents[2]
            js_script = (
                "import { commitClipEditsForRender } from './web/h3c_timeline_model.mjs';\n"
                f"const state = {json.dumps(tl)};\n"
                "commitClipEditsForRender(state, 0, 39);\n"
                "console.log(JSON.stringify(state.boxes[0]));\n"
            )
            proc = subprocess.run(
                [node, "--input-type=module", "-e", js_script],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=True,
            )
            js_box = json.loads(proc.stdout)
            self.assertEqual(rebased_box["frames"], js_box["frames"])
            self.assertEqual(rebased_patch["in_frame"], js_box["patches"][0]["in_frame"])
            self.assertEqual(rebased_patch["out_frame"], js_box["patches"][0]["out_frame"])
            self.assertEqual(rebased_patch["spatial_mask"], js_box["patches"][0]["spatial_mask"])

    def test_prepare_batch_step_rebases_visual_boxes_and_retimed_annotations_and_matches_js(self):
        import shutil
        import subprocess
        from h3_continuity import patches

        tl = {
            "version": 1,
            "prompt": "global",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 90,
                    "prompt": "clip 1",
                    "seed": 42,
                    "seed_mode": "fixed",
                    "trim_in": 12,
                    "trim_out": 72,
                    "speed": 2.0,
                    "reverse": True,
                    "patches": [
                        {
                            "id": "p_boxes",
                            "kind": "ai_chunk",
                            "in_frame": 10,
                            "out_frame": 70,
                            "prompt": "recolor lantern",
                            "seed": 3,
                            "lock_to_boxes": True,
                            "visual_boxes": [
                                {
                                    "id": 1,
                                    "intent": "change",
                                    "note": "Lantern",
                                    "keyframes": [
                                        {"frame": 10, "bbox": [0.1, 0.2, 0.2, 0.2], "visible": True},
                                        {"frame": 40, "bbox": [0.3, 0.2, 0.2, 0.2], "visible": True},
                                        {"frame": 68, "bbox": [0.5, 0.2, 0.2, 0.2], "visible": True},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        prep = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
        )
        rebased_box = prep["timeline"]["boxes"][0]
        self.assertEqual(rebased_box["frames"], 30)
        parsed = patches.parse_patches(rebased_box, rendered_frames=rebased_box["frames"])
        self.assertEqual(len(parsed), 1)
        self.assertEqual(len(parsed[0]["visual_boxes"]), 1)

        node = shutil.which("node")
        if node:
            repo_root = Path(__file__).resolve().parents[2]
            js_script = (
                "import { readFileSync } from 'node:fs';\n"
                "import { commitClipEditsForRender } from './web/h3c_timeline_model.mjs';\n"
                "const state = JSON.parse(readFileSync(0, 'utf8'));\n"
                "commitClipEditsForRender(state, 0, 39);\n"
                "console.log(JSON.stringify(state.boxes[0]));\n"
            )
            proc = subprocess.run(
                [node, "--input-type=module", "-e", js_script],
                input=json.dumps(tl),
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            js_box = json.loads(proc.stdout)
            self.assertEqual(rebased_box["frames"], js_box["frames"])
            self.assertEqual(rebased_box["patches"], js_box["patches"])

    def test_merge_step_mutation_box_starts_handles_deleted_and_rightward_moved_boxes(self):
        from h3_continuity import tracks as track_rules

        tl = {
            "version": 1,
            "requires": [track_rules.FEATURE, "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 107, "trim_out": 10, "cut": True, "prompt": "Short", "seed": 1},
                {"id": "b2", "track": "v1", "start": 10, "frames": 102, "cut": False, "prompt": "Next", "seed": 2},
                {"id": "b3", "track": "v1", "start": 112, "frames": 102, "cut": False, "prompt": "Third", "seed": 3},
            ],
        }
        prep = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
            next_seed=lambda: 99,
        )
        self.assertEqual(prep["mutation"]["box_starts"], {"b2": 22, "b3": 124})

        # Concurrent user edit deletes b2 and moves b3 further right (start=200 > 124).
        pid = "proj_track_shift_edges"
        seq = "seq_track_shift_edges"
        concurrent_tl = copy.deepcopy(tl)
        concurrent_tl["boxes"] = [
            concurrent_tl["boxes"][0],
            {**concurrent_tl["boxes"][2], "start": 200},
        ]
        project_store.save_current(pid, title="Track Shift Edges", sequence=seq, timeline=concurrent_tl)

        self.assertTrue(studio_batches.merge_step_mutation_to_project(pid, seq, prep["mutation"]))
        saved = project_store.load_current(pid)["timeline"]
        self.assertEqual([b["id"] for b in saved["boxes"]], ["b1", "b3"])
        self.assertEqual(saved["boxes"][0]["frames"], 22)
        # b3 was already further right than 124, so write-back keeps 200 instead of pulling it backward.
        self.assertEqual(saved["boxes"][1]["start"], 200)
        track_rules.validate_data(saved)

        # A box_starts-only mutation (empty set/delete) still passes the empty-mutation guard.
        starts_only_mut = {
            "kind": "box",
            "box_id": "b1",
            "set": {},
            "delete": [],
            "box_starts": {"b3": 240},
        }
        self.assertTrue(studio_batches.merge_step_mutation_to_project(pid, seq, starts_only_mut))
        self.assertEqual(project_store.load_current(pid)["timeline"]["boxes"][1]["start"], 240)

    def test_commit_clip_edits_grow_and_shift_reconciles_overlap_switches_and_writeback(self):
        from h3_continuity import tracks as track_rules

        tl = {
            "version": 1,
            "requires": [track_rules.FEATURE, "clip-edits-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 107, "trim_out": 10, "cut": True, "prompt": "Short", "seed": 1},
                {"id": "b2", "track": "v1", "start": 10, "frames": 102, "cut": False, "prompt": "Next", "seed": 2},
                {"id": "b3", "track": "v1", "start": 112, "frames": 102, "cut": False, "prompt": "Third", "seed": 3},
                {"id": "c1", "track": "v2", "start": 10, "frames": 30, "exact": True, "cut": True, "prompt": "Angle B", "seed": 4},
                {"id": "c2", "track": "v2", "start": 150, "frames": 50, "exact": True, "cut": True, "prompt": "Angle B2", "seed": 5},
            ],
            "overlap_switches": [
                # Overlap b2 [10, 112) x c1 [10, 40) is [10, 40); after b1 grows 10->22 and b2 shifts to [22, 124),
                # overlap becomes [22, 40) so at=15, fade=6 must be clamped.
                {"id": "sw1", "from": "b2", "to": "c1", "at": 15, "fade": 6, "sound": "screen"},
            ],
        }
        prep = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
            next_seed=lambda: 99,
        )
        out_tl = prep["timeline"]
        self.assertEqual(out_tl["boxes"][0]["frames"], 22)
        self.assertEqual(out_tl["boxes"][1]["start"], 22)
        self.assertEqual(out_tl["boxes"][2]["start"], 124)
        # Mutation schema stays backwards-compatible (no overlap_switches key added).
        self.assertEqual(set(prep["mutation"].keys()), {"kind", "box_id", "set", "delete", "box_starts"})
        # Strict timeline.parse must pass on prepared timeline.
        timeline.parse(json.dumps(out_tl))
        self.assertEqual(len(out_tl["overlap_switches"]), 1)
        self.assertGreaterEqual(out_tl["overlap_switches"][0]["at"], 25)

        # Save initial project, then simulate concurrent user edit adding a second valid switch on (b3, c2)
        # AND force a revision conflict retry on first save_current call.
        pid = "proj_overlap_grow_shift"
        seq = "seq_overlap_grow_shift"
        project_store.save_current(pid, title="Overlap Grow Shift", sequence=seq, timeline=tl)

        concurrent_tl = copy.deepcopy(tl)
        concurrent_tl["overlap_switches"].append(
            {"id": "sw_concurrent", "from": "b3", "to": "c2", "at": 175, "fade": 4, "sound": "c2"}
        )
        project_store.save_current(pid, title="Overlap Grow Shift", sequence=seq, timeline=concurrent_tl, expected_revision=1)

        real_save = project_store.save_current
        calls = {"n": 0}

        def save_with_one_conflict(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"conflict": True}
            return real_save(*args, **kwargs)

        with mock.patch.object(project_store, "save_current", side_effect=save_with_one_conflict):
            self.assertTrue(studio_batches.merge_step_mutation_to_project(pid, seq, prep["mutation"]))
        self.assertEqual(calls["n"], 2)

        saved = project_store.load_current(pid)["timeline"]
        timeline.parse(json.dumps(saved))
        by_sw_id = {sw["id"]: sw for sw in saved["overlap_switches"]}
        self.assertEqual(set(by_sw_id.keys()), {"sw1", "sw_concurrent"})
        self.assertGreaterEqual(by_sw_id["sw1"]["at"], 25)
        # Concurrent valid switch on unrelated clips is preserved untouched.
        self.assertEqual(by_sw_id["sw_concurrent"], {"id": "sw_concurrent", "from": "b3", "to": "c2", "at": 175, "fade": 4, "sound": "c2"})

    def test_commit_clip_edits_shrink_with_continuing_follower_reconciles_overlap_switches(self):
        from h3_continuity import tracks as track_rules

        # b1 is trimmed to 50f with continuing follower b2 at start=50 -> snaps down from 50 to 39 (grid 17*2+5).
        # c1 [30, 70) overlaps b1 on [30, 50) -> shrinks to [30, 39), clamping sw_clamp (at=45, fade=6).
        # c2 [38, 68) on v3 overlaps b1 on [38, 50) -> shrinks to [38, 39) (1f < 2), removing sw_drop.
        tl = {
            "version": 1,
            "requires": [track_rules.FEATURE, "clip-edits-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
                {"id": "v3", "type": "video", "name": "Video 3"},
            ],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 107, "trim_out": 50, "cut": True, "prompt": "Trimmed", "seed": 1},
                {"id": "b2", "track": "v1", "start": 50, "frames": 102, "cut": False, "prompt": "Follower", "seed": 2},
                {"id": "c1", "track": "v2", "start": 30, "frames": 40, "exact": True, "cut": True, "prompt": "Cam 2", "seed": 3},
                {"id": "c2", "track": "v3", "start": 38, "frames": 30, "exact": True, "cut": True, "prompt": "Cam 3", "seed": 4},
            ],
            "overlap_switches": [
                {"id": "sw_clamp", "from": "b1", "to": "c1", "at": 45, "fade": 6, "sound": "screen"},
                {"id": "sw_drop", "from": "b2", "to": "c2", "at": 58, "fade": 4, "sound": "screen"},
            ],
        }
        # Make sw_drop target b1->c2 in a separate check so we don't conflict with sw_clamp on b1.
        tl_drop = copy.deepcopy(tl)
        tl_drop["overlap_switches"] = [
            {"id": "sw_drop", "from": "b1", "to": "c2", "at": 44, "fade": 4, "sound": "screen"},
        ]

        # 1. Clamp case
        prep = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
            next_seed=lambda: 99,
        )
        out_tl = prep["timeline"]
        self.assertEqual(out_tl["boxes"][0]["frames"], 39)
        self.assertEqual(out_tl["boxes"][1]["start"], 50)
        timeline.parse(json.dumps(out_tl))
        sw_clamp = next(sw for sw in out_tl["overlap_switches"] if sw["id"] == "sw_clamp")
        self.assertEqual(sw_clamp["at"], 36)
        self.assertEqual(sw_clamp["fade"], 6)

        pid = "proj_overlap_shrink"
        seq = "seq_overlap_shrink"
        project_store.save_current(pid, title="Overlap Shrink", sequence=seq, timeline=tl)
        self.assertTrue(studio_batches.merge_step_mutation_to_project(pid, seq, prep["mutation"]))
        saved = project_store.load_current(pid)["timeline"]
        timeline.parse(json.dumps(saved))
        self.assertEqual(next(sw for sw in saved["overlap_switches"] if sw["id"] == "sw_clamp")["at"], 36)

        # 2. Removal case (overlap drops below 2 frames)
        prep_drop = studio_batches.prepare_batch_step(
            tl_drop,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
            next_seed=lambda: 99,
        )
        self.assertEqual(prep_drop["timeline"]["overlap_switches"], [])
        timeline.parse(json.dumps(prep_drop["timeline"]))

        pid_drop = "proj_overlap_shrink_drop"
        project_store.save_current(pid_drop, title="Overlap Shrink Drop", sequence=seq, timeline=tl_drop)
        self.assertTrue(studio_batches.merge_step_mutation_to_project(pid_drop, seq, prep_drop["mutation"]))
        saved_drop = project_store.load_current(pid_drop)["timeline"]
        self.assertEqual(saved_drop["overlap_switches"], [])
        timeline.parse(json.dumps(saved_drop))

    def test_commit_clip_edits_removes_conflicting_overlap_switches_on_shift(self):
        from h3_continuity import tracks as track_rules

        # Initially: b1 [0, 10) (trimmed), continuing follower b2 [10, 44) on v1; c1 [0, 80) on v2; d1 [45, 70) on v3.
        # sw1 is on (b2, c1) over [10, 44) and sw2 is on (d1, c1) over [45, 70) (disjoint, both valid).
        # When b1 snaps up 10->22, b2 shifts to [22, 56), so (b2, c1) [22, 56) now overlaps (d1, c1) [45, 70)
        # while sharing c1 -> conflict, so sw2 must be removed.
        tl = {
            "version": 1,
            "requires": [track_rules.FEATURE, "clip-edits-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
                {"id": "v3", "type": "video", "name": "Video 3"},
            ],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 107, "trim_out": 10, "cut": True, "prompt": "Short", "seed": 1},
                {"id": "b2", "track": "v1", "start": 10, "frames": 34, "cut": False, "prompt": "Mid", "seed": 2},
                {"id": "c1", "track": "v2", "start": 0, "frames": 80, "exact": True, "cut": True, "prompt": "Cam 2", "seed": 3},
                {"id": "d1", "track": "v3", "start": 45, "frames": 25, "exact": True, "cut": True, "prompt": "Cam 3", "seed": 4},
            ],
            "overlap_switches": [
                {"id": "sw1", "from": "b2", "to": "c1", "at": 26, "fade": 4, "sound": "screen"},
                {"id": "sw2", "from": "d1", "to": "c1", "at": 55, "fade": 4, "sound": "screen"},
            ],
        }
        timeline.parse(json.dumps(tl))

        prep = studio_batches.prepare_batch_step(
            tl,
            {"kind": "box", "id": "b1", "number": 1},
            context_frames=39,
            next_seed=lambda: 99,
        )
        out_tl = prep["timeline"]
        self.assertEqual(out_tl["boxes"][0]["frames"], 22)
        self.assertEqual(out_tl["boxes"][1]["start"], 22)
        self.assertEqual([sw["id"] for sw in out_tl["overlap_switches"]], ["sw1"])
        timeline.parse(json.dumps(out_tl))

        pid = "proj_overlap_conflict"
        seq = "seq_overlap_conflict"
        project_store.save_current(pid, title="Overlap Conflict", sequence=seq, timeline=tl)
        self.assertTrue(studio_batches.merge_step_mutation_to_project(pid, seq, prep["mutation"]))
        saved = project_store.load_current(pid)["timeline"]
        self.assertEqual([sw["id"] for sw in saved["overlap_switches"]], ["sw1"])
        timeline.parse(json.dumps(saved))

    async def test_execution_error_pauses_retries_and_builds_draft_video_outside_lock(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 101, "seed_mode": "fixed"},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 202, "seed_mode": "randomize"},
                {"id": "b3", "frames": 73, "cut": True, "prompt": "c3", "seed": 303, "seed_mode": "fixed"},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            {"kind": "box", "id": "b3", "number": 3, "label": "Clip 3"},
        ]
        body = _make_batch_body(sequence="seq_retry", timeline_doc=tl, steps=steps)
        body["keep_seeds"] = True

        build_calls = []
        lock_states = []

        def fake_video_build(req_body, *, cancelled=None):
            lock_states.append(self.runner._lock.locked())
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            batch, _ = await self.runner.create_batch(body)
            pid0 = batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())

            # Step 1 hits a ComfyUI execution_error -> pauses with pause_reason='step_failed' and triggers draft video build.
            step1_batch = studio_batches.get_batch(batch["id"])
            pid1 = step1_batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid1)
            self.server.prompt_queue.complete_prompt(
                pid1,
                status_str="error",
                completed=False,
                messages=[
                    ["execution_error", {"node_id": "9", "node_type": "KSampler", "exception_message": "CUDA OOM"}],
                ],
            )

            self.assertTrue(await self.runner.tick())
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )

            paused = studio_batches.get_batch(batch["id"], include_graph=True)
            self.assertEqual(paused["state"], "paused")
            self.assertEqual(paused["pause_reason"], "step_failed")
            self.assertEqual(paused["current_index"], 1)
            self.assertEqual(paused["completed_steps"], 1)
            self.assertEqual(paused["steps"][0]["state"], "succeeded")
            self.assertEqual(paused["steps"][1]["state"], "failed")
            self.assertEqual(paused["steps"][2]["state"], "pending")
            self.assertTrue(paused["steps"][1].get("keep_seed"))
            self.assertIn("CUDA OOM", paused["error"]["message"])
            self.assertNotEqual(paused["graph_json"], "{}")
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_retry")
            self.assertEqual(build_calls[0]["quality"], "draft")
            self.assertEqual(lock_states, [False])

            # Resume with default skip_failed=False resets Step 1 to pending and re-runs it preserving keep_seed.
            resumed = await self.runner.resume_batch(batch["id"])
            self.assertEqual(resumed["state"], "queued")
            self.assertEqual(resumed["pause_reason"], "")
            self.assertIsNone(resumed["error"])
            self.assertEqual(resumed["steps"][1]["state"], "pending")
            self.assertIsNone(resumed["steps"][1]["error"])

            self.assertTrue(await self.runner.tick())
            row1 = self.server.prompt_queue.queue[0]
            tl1 = json.loads(row1[2]["1"]["inputs"]["timeline"])
            self.assertEqual(tl1.get("render_box"), 2)
            self.assertEqual(tl1["boxes"][1]["seed"], 202)

    async def test_skip_failed_advances_and_finishes_batch_when_last_step_skipped(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]
        batch, _ = await self.runner.create_batch(_make_batch_body(sequence="seq_skip", timeline_doc=tl, steps=steps))
        pid0 = batch["current_prompt_id"]
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(
            pid0,
            status_str="error",
            completed=False,
            messages=[["execution_error", {"exception_message": "Prompt failed"}]],
        )
        self.assertTrue(await self.runner.tick())

        # Skip Step 0 -> marks Step 0 skipped, advances to Step 1 and queues it.
        skipped = await self.runner.resume_batch(batch["id"], skip_failed=True)
        self.assertEqual(skipped["state"], "queued")
        self.assertEqual(skipped["current_index"], 1)
        self.assertEqual(skipped["steps"][0]["state"], "skipped")
        self.assertIsNone(skipped["error"])

        self.assertTrue(await self.runner.tick())
        row1 = self.server.prompt_queue.queue[0]
        pid1 = row1[1]
        tl1 = json.loads(row1[2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl1.get("render_box"), 2)

        # Interrupt Step 1 without cancel_requested -> pauses with pause_reason='step_interrupted'.
        self.server.prompt_queue.start_prompt(pid1)
        self.server.prompt_queue.complete_prompt(
            pid1,
            status_str="error",
            completed=False,
            messages=[["execution_interrupted", {}]],
        )
        self.assertTrue(await self.runner.tick())
        interrupted = studio_batches.get_batch(batch["id"])
        self.assertEqual(interrupted["state"], "paused")
        self.assertEqual(interrupted["pause_reason"], "step_interrupted")
        self.assertEqual(interrupted["steps"][1]["state"], "failed")

        # Skipping the final step finishes the batch as succeeded and prunes terminal payloads.
        finished = await self.runner.resume_batch(batch["id"], skip_failed=True)
        self.assertEqual(finished["state"], "succeeded")
        self.assertEqual(finished["current_index"], 2)
        self.assertEqual([s["state"] for s in finished["steps"]], ["skipped", "skipped"])
        raw_final = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(raw_final["graph_json"], "{}")

    async def test_cancel_after_completed_step_builds_draft_video_and_zero_completed_skips_build(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]
        build_calls = []

        def fake_video_build(req_body, *, cancelled=None):
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            # Cancel with 0 completed steps -> no draft video build.
            b_zero, _ = await self.runner.create_batch(_make_batch_body(sequence="seq_c0", timeline_doc=tl, steps=steps))
            cancelled_zero = await self.runner.cancel_batch(b_zero["id"])
            self.assertEqual(cancelled_zero["state"], "cancelled")
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(build_calls, [])

            # Complete Step 0, then cancel during Step 1 -> terminal cancelled + background draft video build.
            b_one, _ = await self.runner.create_batch(_make_batch_body(sequence="seq_c1", timeline_doc=tl, steps=steps))
            pid0 = b_one["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())

            cancelled_one = await self.runner.cancel_batch(b_one["id"])
            self.assertEqual(cancelled_one["state"], "cancelled")
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_c1")
            self.assertEqual(build_calls[0]["quality"], "draft")

    async def test_http_resume_accepts_empty_body_and_skip_failed_and_rejects_invalid_body(self):
        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = types.SimpleNamespace(instance=self.server)
        self.server._h3c_studio_batches = self.runner

        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]

        with (
            mock.patch.dict(sys.modules, {"server": fake_server_mod}),
            mock.patch("h3_continuity.timeline_api.routes.register"),
            mock.patch("h3_continuity.agent_api.routes.register"),
            mock.patch("h3_continuity.story_vram.register_prompt_hook"),
        ):
            self.assertTrue(routes.register())
            app = web.Application()
            app.add_routes(self.server.routes)
            async with TestClient(TestServer(app)) as client:
                resp = await client.post(
                    "/h3c/timeline/batches",
                    json=_make_batch_body(sequence="seq_http_skip", timeline_doc=tl, steps=steps),
                )
                self.assertEqual(resp.status, 201)
                batch = (await resp.json())["batch"]
                batch_id = batch["id"]
                pid0 = batch["current_prompt_id"]
                self.server.prompt_queue.start_prompt(pid0)
                self.server.prompt_queue.complete_prompt(
                    pid0,
                    status_str="error",
                    completed=False,
                    messages=[["execution_error", {"exception_message": "boom"}]],
                )
                self.assertTrue(await self.runner.tick())

                # Non-boolean skip_failed -> 400.
                bad = await client.post(f"/h3c/timeline/batches/{batch_id}/resume", json={"skip_failed": "yes"})
                self.assertEqual(bad.status, 400)

                # Empty body -> defaults to skip_failed=False (retries Step 0).
                retry_resp = await client.post(f"/h3c/timeline/batches/{batch_id}/resume")
                self.assertEqual(retry_resp.status, 200)
                retry_data = await retry_resp.json()
                self.assertEqual(retry_data["batch"]["state"], "queued")
                self.assertEqual(retry_data["batch"]["current_index"], 0)
                self.assertEqual(retry_data["batch"]["steps"][0]["state"], "pending")

                # Re-submit and fail Step 0 again, then skip_failed=True -> advances to Step 1.
                self.assertTrue(await self.runner.tick())
                pid0_retry = studio_batches.get_batch(batch_id)["current_prompt_id"]
                self.server.prompt_queue.start_prompt(pid0_retry)
                self.server.prompt_queue.complete_prompt(
                    pid0_retry,
                    status_str="error",
                    completed=False,
                    messages=[["execution_error", {"exception_message": "boom again"}]],
                )
                self.assertTrue(await self.runner.tick())

                skip_resp = await client.post(f"/h3c/timeline/batches/{batch_id}/resume", json={"skip_failed": True})
                self.assertEqual(skip_resp.status, 200)
                skip_data = await skip_resp.json()
                self.assertEqual(skip_data["batch"]["state"], "queued")
                self.assertEqual(skip_data["batch"]["current_index"], 1)
                self.assertEqual(skip_data["batch"]["steps"][0]["state"], "skipped")

    async def test_unrendered_mode_rejects_outdated_blockers_with_409_and_pauses_mid_run(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 34, "cut": False, "prompt": "c2", "seed": 2},
            ],
        }
        blocker = {
            "id": "b1",
            "number": 1,
            "caused_by_id": "b2",
            "caused_by_number": 2,
            "reason": "Resolution changed",
            "message": "Clip 2 requires Clip 1 to re-render first (Resolution changed)",
        }
        blocked_plan = {
            "ok": True,
            "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "forced_outdated", "unfreeze_ending": False},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered", "unfreeze_ending": False},
            ],
            "skip_outdated_blocked": {"blocked": True, "blockers": [blocker]},
            "box_meta": {
                "b1": {"id": "b1", "number": 1, "status": "outdated", "following_id": None},
                "b2": {"id": "b2", "number": 2, "status": "pending", "following_id": None},
            },
        }
        body = _make_batch_body(
            sequence="seq_unrendered_blocked",
            mode="unrendered",
            timeline_doc=tl,
            steps=[{"kind": "next", "label": "Run 1"}],
        )
        with mock.patch("h3_continuity.batch_plan.request", return_value=blocked_plan):
            with self.assertRaises(studio_batches.BatchError) as ctx:
                await self.runner.create_batch(body)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.code, "skip_outdated_blocked")
        self.assertEqual(ctx.exception.details["blockers"], [blocker])
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # Also verify HTTP endpoint returns 409 with structured blockers.
        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = types.SimpleNamespace(instance=self.server)
        self.server._h3c_studio_batches = self.runner
        with (
            mock.patch.dict(sys.modules, {"server": fake_server_mod}),
            mock.patch("h3_continuity.timeline_api.routes.register"),
            mock.patch("h3_continuity.agent_api.routes.register"),
            mock.patch("h3_continuity.story_vram.register_prompt_hook"),
            mock.patch("h3_continuity.batch_plan.request", return_value=blocked_plan),
        ):
            routes.register()
            app = web.Application()
            app.add_routes(self.server.routes)
            async with TestClient(TestServer(app)) as client:
                resp = await client.post("/h3c/timeline/batches", json=body)
                self.assertEqual(resp.status, 409)
                payload = await resp.json()
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["code"], "skip_outdated_blocked")
                self.assertEqual(payload["blockers"], [blocker])
                self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # Mid-run blocker appearing before Step 1 pauses the batch instead of submitting.
        mid_plans = iter([
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ], "skip_outdated_blocked": {"blocked": False, "blockers": []}},
            {"ok": True, "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ], "skip_outdated_blocked": {"blocked": False, "blockers": []}},
            blocked_plan,
        ])
        body2 = _make_batch_body(
            sequence="seq_unrendered_mid_block",
            mode="unrendered",
            timeline_doc=tl,
            steps=[{"kind": "next", "label": "Run 1"}, {"kind": "next", "label": "Run 2"}],
        )
        with mock.patch("h3_continuity.batch_plan.request", side_effect=lambda _b: next(mid_plans)):
            batch, _ = await self.runner.create_batch(body2)
            pid0 = batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())

        paused = studio_batches.get_batch(batch["id"])
        self.assertEqual(paused["state"], "paused")
        self.assertEqual(paused["pause_reason"], "step_failed")
        self.assertEqual(paused["error"]["code"], "skip_outdated_blocked")
        self.assertEqual(paused["error"]["blockers"], [blocker])
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

    async def test_unrendered_mode_preserves_unfreeze_ending_within_batch_window_only(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1, "seed_mode": "fixed"},
                {"id": "b2", "frames": 34, "cut": False, "prompt": "c2", "seed": 2, "seed_mode": "fixed"},
            ],
        }
        plan_with_unfreeze = {
            "ok": True,
            "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered", "unfreeze_ending": True},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered", "unfreeze_ending": False},
            ],
            "skip_outdated_blocked": {"blocked": False, "blockers": []},
            "box_meta": {
                "b1": {"id": "b1", "number": 1, "status": "pending", "following_id": "b2"},
                "b2": {"id": "b2", "number": 2, "status": "pending", "following_id": None},
            },
        }
        # Window of 2 includes follower b2 -> preserves unfreeze_ending=True on b1.
        body_two = _make_batch_body(
            sequence="seq_unfreeze_in_window",
            mode="unrendered",
            timeline_doc=tl,
            steps=[{"kind": "next", "label": "Run 1"}, {"kind": "next", "label": "Run 2"}],
        )
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_with_unfreeze):
            batch_two, _ = await self.runner.create_batch(body_two)
        row0 = self.server.prompt_queue.queue[-1]
        tl0 = json.loads(row0[2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl0.get("render_box"), 1)
        self.assertTrue(tl0.get("unfreeze_ending"))
        self.assertTrue(batch_two["steps"][0].get("unfreeze_ending"))
        await self.runner.cancel_batch(batch_two["id"])

        # Window of 1 excludes follower b2 -> clears unfreeze_ending on b1.
        body_one = _make_batch_body(
            sequence="seq_unfreeze_outside_window",
            mode="unrendered",
            timeline_doc=tl,
            steps=[{"kind": "next", "label": "Run 1"}],
        )
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_with_unfreeze):
            batch_one, _ = await self.runner.create_batch(body_one)
        row_one = self.server.prompt_queue.queue[-1]
        tl_one = json.loads(row_one[2]["1"]["inputs"]["timeline"])
        self.assertEqual(tl_one.get("render_box"), 1)
        self.assertNotIn("unfreeze_ending", tl_one)
        self.assertFalse(batch_one["steps"][0].get("unfreeze_ending", False))

    async def test_steps_mode_validates_all_steps_prerequisites_continuations_and_unfreeze_ending(self):
        # 1) Ineligible later step (Step 1 is frozen) rejected before queueing Step 0.
        tl_frozen = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2,
                 "freeze": {"frames": 24, "source_take": "t1"}},
            ],
        }
        with self.assertRaises(studio_batches.BatchError) as ctx_frozen:
            await self.runner.create_batch(
                _make_batch_body(
                    sequence="seq_steps_frozen",
                    timeline_doc=tl_frozen,
                    steps=[
                        {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                        {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
                    ],
                )
            )
        self.assertEqual(ctx_frozen.exception.status, 400)
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        tl_cont = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 34, "cut": False, "prompt": "c2", "seed": 2},
            ],
        }

        # 2) Missing pending continuing predecessor (b2 without b1) rejected before queueing Step 0.
        with self.assertRaises(studio_batches.BatchError) as ctx_pending_pre:
            await self.runner.create_batch(
                _make_batch_body(
                    sequence="seq_steps_pending_pre",
                    timeline_doc=tl_cont,
                    steps=[{"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"}],
                )
            )
        self.assertEqual(ctx_pending_pre.exception.status, 409)
        self.assertEqual(ctx_pending_pre.exception.code, "batch_plan_invalid")
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # 3) Missing planner upstream_prerequisite (outdated b1 required by b2).
        plan_prereq = {
            "ok": True,
            "steps": [],
            "box_meta": {
                "b1": {"id": "b1", "number": 1, "status": "outdated", "following_id": None,
                       "incompatible_rebuild": False, "required_continuations": [], "upstream_prerequisites": []},
                "b2": {"id": "b2", "number": 2, "status": "pending", "following_id": None,
                       "incompatible_rebuild": False, "required_continuations": [],
                       "upstream_prerequisites": [{"id": "b1", "number": 1, "reason": "Resolution changed"}]},
            },
        }
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_prereq):
            with self.assertRaises(studio_batches.BatchError) as ctx_pre:
                await self.runner.create_batch(
                    _make_batch_body(
                        sequence="seq_steps_outdated_pre",
                        timeline_doc=tl_cont,
                        steps=[{"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"}],
                    )
                )
        self.assertEqual(ctx_pre.exception.status, 409)
        self.assertEqual(ctx_pre.exception.code, "batch_plan_invalid")
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # 4) Missing incompatible-rebuild required continuation (b1 rebuild requires b2).
        plan_incompat = {
            "ok": True,
            "steps": [],
            "box_meta": {
                "b1": {"id": "b1", "number": 1, "status": "outdated", "following_id": "b2",
                       "incompatible_rebuild": True, "incompatible_reason": "Length changed",
                       "required_continuations": ["b2"], "upstream_prerequisites": []},
                "b2": {"id": "b2", "number": 2, "status": "done", "following_id": None,
                       "incompatible_rebuild": False, "required_continuations": [], "upstream_prerequisites": []},
            },
        }
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_incompat):
            with self.assertRaises(studio_batches.BatchError) as ctx_inc:
                await self.runner.create_batch(
                    _make_batch_body(
                        sequence="seq_steps_missing_cont",
                        timeline_doc=tl_cont,
                        steps=[{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1", "unfreeze_ending": True}],
                    )
                )
        self.assertEqual(ctx_inc.exception.status, 409)
        self.assertEqual(ctx_inc.exception.code, "batch_plan_invalid")
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # 5) Inconsistent unfreeze_ending: saved follower b2 IS in batch, but b1 has unfreeze_ending=False.
        plan_saved_follower = {
            "ok": True,
            "steps": [],
            "box_meta": {
                "b1": {"id": "b1", "number": 1, "status": "outdated", "following_id": "b2",
                       "incompatible_rebuild": False, "required_continuations": [], "upstream_prerequisites": []},
                "b2": {"id": "b2", "number": 2, "status": "outdated", "following_id": None,
                       "incompatible_rebuild": False, "required_continuations": [], "upstream_prerequisites": []},
            },
        }
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_saved_follower):
            with self.assertRaises(studio_batches.BatchError) as ctx_unf_false:
                await self.runner.create_batch(
                    _make_batch_body(
                        sequence="seq_steps_unfreeze_false",
                        timeline_doc=tl_cont,
                        steps=[
                            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1", "unfreeze_ending": False},
                            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
                        ],
                    )
                )
        self.assertEqual(ctx_unf_false.exception.status, 409)
        self.assertEqual(ctx_unf_false.exception.code, "batch_plan_invalid")
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # 6) Inconsistent unfreeze_ending: saved follower b2 is NOT in batch, but b1 has unfreeze_ending=True.
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_saved_follower):
            with self.assertRaises(studio_batches.BatchError) as ctx_unf_true:
                await self.runner.create_batch(
                    _make_batch_body(
                        sequence="seq_steps_unfreeze_true",
                        timeline_doc=tl_cont,
                        steps=[
                            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1", "unfreeze_ending": True},
                        ],
                    )
                )
        self.assertEqual(ctx_unf_true.exception.status, 409)
        self.assertEqual(ctx_unf_true.exception.code, "batch_plan_invalid")
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        # 7) Consistent steps batch (b1 with unfreeze_ending=True followed by b2) succeeds.
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_incompat):
            ok_batch, created = await self.runner.create_batch(
                _make_batch_body(
                    sequence="seq_steps_consistent",
                    timeline_doc=tl_cont,
                    steps=[
                        {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1", "unfreeze_ending": True},
                        {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
                    ],
                )
            )
        self.assertTrue(created)
        self.assertEqual(ok_batch["state"], "running")

    async def test_skip_failed_blocks_dependents_across_continuation_memory_loop_layer_and_bridge(self):
        async def _create_and_fail_step0(sequence: str, tl: dict, steps: list[dict]) -> dict:
            batch, _ = await self.runner.create_batch(
                _make_batch_body(sequence=sequence, timeline_doc=tl, steps=steps)
            )
            pid0 = batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(
                pid0,
                status_str="error",
                completed=False,
                messages=[["execution_error", {"exception_message": "step 0 failed"}]],
            )
            self.assertTrue(await self.runner.tick())
            return studio_batches.get_batch(batch["id"])

        # 1) Continuation order (direct + transitive b1 -> b2 -> b3).
        tl_cont = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 34, "cut": False, "prompt": "c2", "seed": 2},
                {"id": "b3", "frames": 34, "cut": False, "prompt": "c3", "seed": 3},
            ],
        }
        b_cont = await _create_and_fail_step0(
            "seq_skip_cont",
            tl_cont,
            [
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
                {"kind": "box", "id": "b3", "number": 3, "label": "Clip 3"},
            ],
        )
        with self.assertRaises(studio_batches.BatchError) as ctx_cont:
            await self.runner.resume_batch(b_cont["id"], skip_failed=True)
        self.assertEqual(ctx_cont.exception.status, 409)
        self.assertEqual(ctx_cont.exception.code, "skip_blocked_by_dependents")
        self.assertEqual([s["id"] for s in ctx_cont.exception.details["blocked_steps"]], ["b2", "b3"])
        self.assertEqual(studio_batches.get_batch(b_cont["id"])["state"], "paused")
        await self.runner.cancel_batch(b_cont["id"])

        # 2) Visual memory consumer (even after a cut).
        tl_mem = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2,
                 "memory": "selected", "memories": [{"box": "b1", "frame": 0}]},
            ],
        }
        b_mem = await _create_and_fail_step0(
            "seq_skip_mem",
            tl_mem,
            [
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            ],
        )
        with self.assertRaises(studio_batches.BatchError) as ctx_mem:
            await self.runner.resume_batch(b_mem["id"], skip_failed=True)
        self.assertEqual(ctx_mem.exception.status, 409)
        self.assertEqual([s["id"] for s in ctx_mem.exception.details["blocked_steps"]], ["b2"])
        self.assertEqual(studio_batches.get_batch(b_mem["id"])["state"], "paused")
        await self.runner.cancel_batch(b_mem["id"])

        # 3) Loop-closing consumer (Clip 2 loops to Clip 1).
        tl_loop = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "loop_to_start": True, "prompt": "c2", "seed": 2},
            ],
        }
        b_loop = await _create_and_fail_step0(
            "seq_skip_loop",
            tl_loop,
            [
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            ],
        )
        with self.assertRaises(studio_batches.BatchError) as ctx_loop:
            await self.runner.resume_batch(b_loop["id"], skip_failed=True)
        self.assertEqual(ctx_loop.exception.status, 409)
        self.assertEqual([s["id"] for s in ctx_loop.exception.details["blocked_steps"]], ["b2"])
        self.assertEqual(studio_batches.get_batch(b_loop["id"])["state"], "paused")
        await self.runner.cancel_batch(b_loop["id"])

        # 4) Layer owned by the failed clip.
        tl_layer = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1,
                 "layers": [{"id": "l1", "seed": 2}],
                 "switch": {"start": "b1", "fade": 0, "cuts": [{"at": 36, "to": "l1"}]}},
            ],
        }
        b_layer = await _create_and_fail_step0(
            "seq_skip_layer",
            tl_layer,
            [
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "layer", "id": "l1", "box_id": "b1", "box_number": 1, "label": "Clip 1 · Alt"},
            ],
        )
        with self.assertRaises(studio_batches.BatchError) as ctx_layer:
            await self.runner.resume_batch(b_layer["id"], skip_failed=True)
        self.assertEqual(ctx_layer.exception.status, 409)
        self.assertEqual([(s["kind"], s["id"]) for s in ctx_layer.exception.details["blocked_steps"]], [("layer", "l1")])
        self.assertEqual(studio_batches.get_batch(b_layer["id"])["state"], "paused")
        await self.runner.cancel_batch(b_layer["id"])

        # 5) Bridge touching the failed clip (b1 is prev_id of bridge before b2).
        tl_bridge = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
            "bridges": [{"before": "b2", "frames": 12}],
        }
        b_bridge = await _create_and_fail_step0(
            "seq_skip_bridge",
            tl_bridge,
            [
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "bridge", "id": "b2", "number": 2, "label": "Bridge before Clip 2"},
            ],
        )
        with self.assertRaises(studio_batches.BatchError) as ctx_bridge:
            await self.runner.resume_batch(b_bridge["id"], skip_failed=True)
        self.assertEqual(ctx_bridge.exception.status, 409)
        self.assertEqual([(s["kind"], s["id"]) for s in ctx_bridge.exception.details["blocked_steps"]], [("bridge", "b2")])
        self.assertEqual(studio_batches.get_batch(b_bridge["id"])["state"], "paused")
        await self.runner.cancel_batch(b_bridge["id"])

    async def test_unrendered_mode_blocks_unsafe_skip_and_refuses_to_submit_dependent_of_skipped_clip(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 34, "cut": False, "prompt": "c2", "seed": 2},
            ],
        }
        plan_both = {
            "ok": True,
            "steps": [
                {"kind": "box", "id": "b1", "number": 1, "role": "unrendered"},
                {"kind": "box", "id": "b2", "number": 2, "role": "unrendered"},
            ],
            "skip_outdated_blocked": {"blocked": False, "blockers": []},
            "box_meta": {
                "b1": {"id": "b1", "number": 1, "status": "pending", "following_id": None},
                "b2": {"id": "b2", "number": 2, "status": "pending", "following_id": None},
            },
        }
        body = _make_batch_body(
            sequence="seq_unrendered_skip_dep",
            mode="unrendered",
            timeline_doc=tl,
            steps=[{"kind": "next", "label": "Run 1"}, {"kind": "next", "label": "Run 2"}],
        )
        with mock.patch("h3_continuity.batch_plan.request", return_value=plan_both):
            batch, _ = await self.runner.create_batch(body)
            pid0 = batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(
                pid0,
                status_str="error",
                completed=False,
                messages=[["execution_error", {"exception_message": "b1 failed"}]],
            )
            self.assertTrue(await self.runner.tick())

            # Skipping failed b1 in unrendered mode is blocked because b2 continues from b1.
            with self.assertRaises(studio_batches.BatchError) as ctx_skip:
                await self.runner.resume_batch(batch["id"], skip_failed=True)
            self.assertEqual(ctx_skip.exception.status, 409)
            self.assertEqual(ctx_skip.exception.code, "skip_blocked_by_dependents")
            self.assertEqual([s["id"] for s in ctx_skip.exception.details["blocked_steps"]], ["b2"])
            self.assertEqual(studio_batches.get_batch(batch["id"])["state"], "paused")

            # Even if Step 0 was previously marked skipped in DB, _submit_current_step refuses to submit dependent b2.
            cur = studio_batches.get_batch(batch["id"])
            steps_mut = copy.deepcopy(cur["steps"])
            steps_mut[0]["state"] = "skipped"
            studio_batches.update_batch(
                batch["id"],
                {"state": "queued", "current_index": 1, "steps": steps_mut, "error": None, "pause_reason": ""},
            )
            self.assertTrue(await self.runner.tick())

        paused_after = studio_batches.get_batch(batch["id"])
        self.assertEqual(paused_after["state"], "paused")
        self.assertEqual(paused_after["pause_reason"], "step_failed")
        self.assertEqual(paused_after["error"]["code"], "skipped_dependency_blocked")
        self.assertEqual(paused_after["error"]["skipped_box_ids"], ["b1"])
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

    async def test_idle_runner_performs_zero_db_queries_and_wakes_on_create_and_resume(self):
        runner = studio_batches.StudioBatchRunner(self.server, poll_interval=0.02, validator=self.validator)
        self.addAsyncCleanup(runner.close)

        startup_conns = 0
        orig_connect = studio_db.connect

        def count_startup(*args, **kwargs):
            nonlocal startup_conns
            startup_conns += 1
            return orig_connect(*args, **kwargs)

        with mock.patch.object(studio_db, "connect", side_effect=count_startup):
            await runner.start()
            # Let the background loop run its single initial empty check and enter idle sleep.
            await asyncio.sleep(0.06)

        # Startup recovery (1 query) + single combined idle existence check (1 query) = 2 connections total.
        self.assertEqual(startup_conns, 2)

        idle_conns = 0

        def count_idle(*args, **kwargs):
            nonlocal idle_conns
            idle_conns += 1
            return orig_connect(*args, **kwargs)

        # Wait 10x poll_interval while idle: must open zero SQLite connections.
        with mock.patch.object(studio_db, "connect", side_effect=count_idle):
            await asyncio.sleep(0.2)
        self.assertEqual(idle_conns, 0)

        # Creating a batch wakes the runner and starts Step 0.
        tl = {"version": 1, "prompt": "s", "boxes": [{"id": "b1", "frames": 73, "prompt": "p1", "seed": 1, "seed_mode": "fixed"}]}
        steps = [{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"}]
        batch, created = await runner.create_batch(
            _make_batch_body(sequence="seq_idle_wake", timeline_doc=tl, steps=steps)
        )
        self.assertTrue(created)
        self.assertEqual(batch["state"], "running")
        batch_id = batch["id"]

        # Pausing a pending step transitions to paused; once idle again, zero DB polling occurs.
        paused = await runner.pause_batch(batch_id)
        self.assertEqual(paused["state"], "paused")
        await asyncio.sleep(0.06)

        paused_idle_conns = 0

        def count_paused_idle(*args, **kwargs):
            nonlocal paused_idle_conns
            paused_idle_conns += 1
            return orig_connect(*args, **kwargs)

        with mock.patch.object(studio_db, "connect", side_effect=count_paused_idle):
            await asyncio.sleep(0.15)
        self.assertEqual(paused_idle_conns, 0)

        # Resuming wakes the sleeping runner immediately without calling tick() manually.
        resumed = await runner.resume_batch(batch_id)
        self.assertEqual(resumed["state"], "queued")

        deadline = asyncio.get_running_loop().time() + 1.0
        while asyncio.get_running_loop().time() < deadline:
            cur = studio_batches.get_batch(batch_id)
            if cur is not None and cur["state"] == "running" and cur.get("current_prompt_id"):
                break
            await asyncio.sleep(0.01)
        cur = studio_batches.get_batch(batch_id)
        self.assertIsNotNone(cur)
        self.assertEqual(cur["state"], "running")
        self.assertIsNotNone(cur["current_prompt_id"])

        # Complete the prompt and confirm the runner returns to zero-query idle sleep.
        pid = cur["current_prompt_id"]
        self.server.prompt_queue.start_prompt(pid)
        self.server.prompt_queue.complete_prompt(pid)
        deadline = asyncio.get_running_loop().time() + 1.0
        while asyncio.get_running_loop().time() < deadline:
            cur = studio_batches.get_batch(batch_id)
            if cur is not None and cur["state"] == "succeeded":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(studio_batches.get_batch(batch_id)["state"], "succeeded")
        await asyncio.sleep(0.06)

        post_done_conns = 0

        def count_post_done(*args, **kwargs):
            nonlocal post_done_conns
            post_done_conns += 1
            return orig_connect(*args, **kwargs)

        with mock.patch.object(studio_db, "connect", side_effect=count_post_done):
            await asyncio.sleep(0.15)
        self.assertEqual(post_done_conns, 0)

    async def test_active_noop_ticks_project_status_columns_without_blob_reads_or_deepcopy(self):
        from contextlib import contextmanager

        pad = "z" * 4096
        body = _make_batch_body(sequence="seq_proj", workflow={"nodes": [], "pad": pad})
        body["base_timeline"]["pad"] = pad
        batch, created = await self.runner.create_batch(body)
        self.assertTrue(created)
        self.assertEqual(batch["state"], "running")
        pid = batch["current_prompt_id"]

        executed_sql: list[str] = []
        fetched_cols: set[str] = set()
        orig_connect = studio_db.connect

        class _TraceCursor:
            def __init__(self, cur):
                self._cur = cur

            def _record(self, row):
                if row is not None:
                    fetched_cols.update(row.keys())

            def fetchone(self):
                row = self._cur.fetchone()
                self._record(row)
                return row

            def fetchall(self):
                rows = self._cur.fetchall()
                for r in rows:
                    self._record(r)
                return rows

            def __getattr__(self, name):
                return getattr(self._cur, name)

        class _TraceConn:
            def __init__(self, conn):
                self._conn = conn

            def execute(self, sql, *args, **kwargs):
                executed_sql.append(sql)
                return _TraceCursor(self._conn.execute(sql, *args, **kwargs))

            def __getattr__(self, name):
                return getattr(self._conn, name)

        @contextmanager
        def tracing_connect(*args, **kwargs):
            with orig_connect(*args, **kwargs) as conn:
                yield _TraceConn(conn)

        orig_deepcopy = copy.deepcopy
        deepcopy_calls = 0

        def counting_deepcopy(x, memo=None):
            nonlocal deepcopy_calls
            deepcopy_calls += 1
            return orig_deepcopy(x, memo)

        # Pending no-op ticks must not select blob columns or deepcopy steps.
        with (
            mock.patch.object(studio_db, "connect", side_effect=tracing_connect),
            mock.patch.object(copy, "deepcopy", side_effect=counting_deepcopy),
        ):
            for _ in range(5):
                self.assertFalse(await self.runner.tick())

        self.assertEqual(len(executed_sql), 5)
        for sql in executed_sql:
            self.assertNotIn("SELECT *", sql)
            self.assertNotIn("graph_json", sql)
            self.assertNotIn("base_timeline_json", sql)
            self.assertNotIn("steps_json", sql)
        self.assertTrue(fetched_cols.isdisjoint({"graph_json", "base_timeline_json", "steps_json"}))
        self.assertEqual(deepcopy_calls, 0)

        # Transition prompt to running: first tick updates step state from queued -> running.
        self.server.prompt_queue.start_prompt(pid)
        self.assertFalse(await self.runner.tick())
        refreshed = studio_batches.get_batch(batch["id"])
        self.assertEqual(refreshed["steps"][0]["state"], "running")

        # Subsequent steady running ticks must not select blob columns or deepcopy steps.
        executed_sql.clear()
        fetched_cols.clear()
        deepcopy_calls = 0
        with (
            mock.patch.object(studio_db, "connect", side_effect=tracing_connect),
            mock.patch.object(copy, "deepcopy", side_effect=counting_deepcopy),
        ):
            for _ in range(5):
                self.assertFalse(await self.runner.tick())

        self.assertEqual(len(executed_sql), 5)
        for sql in executed_sql:
            self.assertNotIn("SELECT *", sql)
            self.assertNotIn("graph_json", sql)
            self.assertNotIn("base_timeline_json", sql)
            self.assertNotIn("steps_json", sql)
        self.assertTrue(fetched_cols.isdisjoint({"graph_json", "base_timeline_json", "steps_json"}))
        self.assertEqual(deepcopy_calls, 0)

    async def test_inspect_prompt_runs_off_event_loop_thread(self):
        body = _make_batch_body(sequence="seq_thread")
        batch, created = await self.runner.create_batch(body)
        self.assertTrue(created)

        loop_thread = threading.current_thread()
        observed_threads: list[threading.Thread] = []
        orig_inspect = self.runner._inspect_prompt

        def recording_inspect(prompt_id):
            observed_threads.append(threading.current_thread())
            return orig_inspect(prompt_id)

        with mock.patch.object(self.runner, "_inspect_prompt", side_effect=recording_inspect):
            self.assertFalse(await self.runner.tick())

        self.assertEqual(len(observed_threads), 1)
        self.assertIsNot(observed_threads[0], loop_thread)

    async def test_pre_enqueue_sqlite_error_pauses_batch_without_enqueueing(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 11, "seed_mode": "randomize"},
            ],
        }
        body = _make_batch_body(
            sequence="seq_pre_err",
            timeline_doc=tl,
            steps=[{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"}],
        )
        orig_update = studio_batches.update_batch
        update_calls = 0

        def fail_first_update(batch_id, updates, *, prune_terminal=False):
            nonlocal update_calls
            update_calls += 1
            if update_calls == 1:
                raise sqlite3.OperationalError("database is locked")
            return orig_update(batch_id, updates, prune_terminal=prune_terminal)

        start_number = self.server.number
        with (
            mock.patch.object(studio_batches, "update_batch", side_effect=fail_first_update),
            mock.patch("h3_continuity.story_vram.enqueue_release_gate_if_needed") as gate,
        ):
            batch, created = await self.runner.create_batch(body)

        self.assertTrue(created)
        self.assertEqual(self.server.prompt_queue.put_calls, [])
        self.assertEqual(self.server.prompt_queue.queue, [])
        self.assertEqual(self.server.number, start_number)
        gate.assert_not_called()

        stored = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(stored["state"], "paused")
        self.assertEqual(stored["pause_reason"], "step_failed")
        self.assertIsNone(stored["current_prompt_id"])
        self.assertEqual(stored["steps"][0]["state"], "failed")
        self.assertIsNone(stored["steps"][0]["prompt_id"])
        self.assertEqual(stored["error"]["code"], "submit_failed")
        self.assertEqual(json.loads(stored["base_timeline_json"])["boxes"][0]["seed"], 11)

    async def test_post_enqueue_sqlite_error_preserves_prompt_id_and_reconciles_without_duplicates(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 11, "seed_mode": "fixed"},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 22, "seed_mode": "fixed"},
            ],
        }
        body = _make_batch_body(
            sequence="seq_post_err",
            timeline_doc=tl,
            steps=[
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            ],
        )
        orig_update = studio_batches.update_batch
        update_calls = 0

        def fail_second_update(batch_id, updates, *, prune_terminal=False):
            nonlocal update_calls
            update_calls += 1
            if update_calls == 2:
                raise sqlite3.OperationalError("database is locked")
            return orig_update(batch_id, updates, prune_terminal=prune_terminal)

        with mock.patch.object(studio_batches, "update_batch", side_effect=fail_second_update):
            batch, created = await self.runner.create_batch(body)

        self.assertTrue(created)
        self.assertEqual(len(self.server.prompt_queue.put_calls), 1)
        pid0 = self.server.prompt_queue.put_calls[0][1]

        stored = studio_batches.get_batch(batch["id"])
        self.assertIn(stored["state"], studio_batches.RUNNING_STATES)
        self.assertEqual(stored["current_prompt_id"], pid0)
        self.assertEqual(stored["steps"][0]["state"], "submitting")
        self.assertEqual(stored["steps"][0]["prompt_id"], pid0)

        with mock.patch.object(
            self.runner, "_submit_current_step", wraps=self.runner._submit_current_step
        ) as submit_spy:
            # While pending, tick reconciles without re-entering _submit_current_step and
            # promotes batch state queued -> running and step state submitting -> queued.
            self.assertFalse(await self.runner.tick())
            self.assertEqual(submit_spy.call_count, 0)
            self.assertEqual(len(self.server.prompt_queue.put_calls), 1)
            pending_reconciled = studio_batches.get_batch(batch["id"])
            self.assertEqual(pending_reconciled["state"], "running")
            self.assertEqual(pending_reconciled["steps"][0]["state"], "queued")

            # Once running, step transitions from queued -> running with no duplicate enqueue.
            self.server.prompt_queue.start_prompt(pid0)
            self.assertFalse(await self.runner.tick())
            self.assertEqual(submit_spy.call_count, 0)
            self.assertEqual(len(self.server.prompt_queue.put_calls), 1)
            running_state = studio_batches.get_batch(batch["id"])
            self.assertEqual(running_state["steps"][0]["state"], "running")

            # On completion, step 0 succeeds and step 1 is submitted cleanly.
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())
            self.assertEqual(submit_spy.call_count, 1)
            self.assertEqual(len(self.server.prompt_queue.put_calls), 2)

        after = studio_batches.get_batch(batch["id"])
        self.assertEqual(after["state"], "running")
        self.assertEqual(after["completed_steps"], 1)
        self.assertEqual(after["current_index"], 1)
        self.assertEqual(after["steps"][0]["state"], "succeeded")
        self.assertEqual(after["steps"][1]["state"], "queued")

    async def test_post_enqueue_sqlite_error_preserves_randomized_seed_timeline_and_project_writeback(self):
        # 1) Reconciled while pending: promotes submitting -> queued, commits base_timeline_json
        #    and writes back the randomized seed to the project before Step 1 runs.
        pid = "proj_rand_post_err"
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 11, "seed_mode": "randomize"},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 22, "seed_mode": "fixed"},
            ],
        }
        project_store.save_current(pid, title="Randomize Survival", sequence="seq_rand_post_err", timeline=tl)
        body = _make_batch_body(
            sequence="seq_rand_post_err",
            project_id=pid,
            timeline_doc=tl,
            steps=[
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            ],
        )
        orig_update = studio_batches.update_batch
        update_calls = 0

        def fail_second_update(batch_id, updates, *, prune_terminal=False):
            nonlocal update_calls
            update_calls += 1
            if update_calls == 2:
                raise sqlite3.OperationalError("database is locked")
            return orig_update(batch_id, updates, prune_terminal=prune_terminal)

        with mock.patch.object(studio_batches, "update_batch", side_effect=fail_second_update):
            batch, created = await self.runner.create_batch(body)

        self.assertTrue(created)
        self.assertEqual(len(self.server.prompt_queue.put_calls), 1)
        prompt_row0 = self.server.prompt_queue.put_calls[0]
        pid0 = prompt_row0[1]
        enqueued_tl0 = json.loads(prompt_row0[2]["1"]["inputs"]["timeline"])
        rendered_seed0 = enqueued_tl0["boxes"][0]["seed"]
        self.assertNotEqual(rendered_seed0, 11)

        # Immediately after the post-enqueue SQLite failure, DB still has pre-mutation seed & submitting state.
        stored = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(stored["state"], "queued")
        self.assertEqual(stored["steps"][0]["state"], "submitting")
        self.assertEqual(json.loads(stored["base_timeline_json"])["boxes"][0]["seed"], 11)
        self.assertEqual(project_store.load_current(pid)["timeline"]["boxes"][0]["seed"], 11)

        # Pending reconciliation flushes stashed base_timeline_json + project write-back and promotes states.
        self.assertFalse(await self.runner.tick())
        reconciled = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(reconciled["state"], "running")
        self.assertEqual(reconciled["steps"][0]["state"], "queued")
        self.assertEqual(json.loads(reconciled["base_timeline_json"])["boxes"][0]["seed"], rendered_seed0)
        self.assertEqual(project_store.load_current(pid)["timeline"]["boxes"][0]["seed"], rendered_seed0)
        self.assertEqual(self.runner._uncommitted_step_mutations, {})

        # Step 0 completes -> Step 1 inherits the committed randomized seed in its enqueued timeline.
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(pid0)
        self.assertTrue(await self.runner.tick())
        self.assertEqual(len(self.server.prompt_queue.put_calls), 2)
        enqueued_tl1 = json.loads(self.server.prompt_queue.put_calls[1][2]["1"]["inputs"]["timeline"])
        self.assertEqual(enqueued_tl1["boxes"][0]["seed"], rendered_seed0)
        await self.runner.cancel_batch(batch["id"])

        # 2) Direct submitting -> history(success) (skipping pending/running polls) also flushes mutation.
        pid2 = "proj_rand_direct"
        project_store.save_current(pid2, title="Direct History Survival", sequence="seq_rand_direct", timeline=tl)
        body2 = _make_batch_body(
            sequence="seq_rand_direct",
            project_id=pid2,
            timeline_doc=tl,
            steps=[
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            ],
        )
        update_calls = 0
        with mock.patch.object(studio_batches, "update_batch", side_effect=fail_second_update):
            batch2, _ = await self.runner.create_batch(body2)
        prompt_row_direct = self.server.prompt_queue.put_calls[-1]
        pid_direct = prompt_row_direct[1]
        rendered_seed_direct = json.loads(prompt_row_direct[2]["1"]["inputs"]["timeline"])["boxes"][0]["seed"]
        self.assertNotEqual(rendered_seed_direct, 11)

        self.server.prompt_queue.start_prompt(pid_direct)
        self.server.prompt_queue.complete_prompt(pid_direct)
        self.assertTrue(await self.runner.tick())

        stored2 = studio_batches.get_batch(batch2["id"], include_graph=True)
        self.assertEqual(json.loads(stored2["base_timeline_json"])["boxes"][0]["seed"], rendered_seed_direct)
        self.assertEqual(project_store.load_current(pid2)["timeline"]["boxes"][0]["seed"], rendered_seed_direct)
        enqueued_tl1_direct = json.loads(self.server.prompt_queue.put_calls[-1][2]["1"]["inputs"]["timeline"])
        self.assertEqual(enqueued_tl1_direct["boxes"][0]["seed"], rendered_seed_direct)
        self.assertEqual(self.runner._uncommitted_step_mutations, {})

    async def test_prompt_queue_put_failure_after_intent_resolves_via_missing_strike_reconciliation(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 11, "seed_mode": "randomize"},
            ],
        }
        body = _make_batch_body(
            sequence="seq_put_err",
            timeline_doc=tl,
            steps=[{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"}],
        )

        with mock.patch.object(
            self.server.prompt_queue, "put", side_effect=RuntimeError("queue unavailable")
        ):
            batch, created = await self.runner.create_batch(body)

        self.assertTrue(created)
        self.assertEqual(self.server.prompt_queue.queue, [])
        stored = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertIn(stored["state"], studio_batches.RUNNING_STATES)
        self.assertIsNotNone(stored["current_prompt_id"])
        self.assertEqual(stored["steps"][0]["state"], "submitting")
        self.assertEqual(stored["steps"][0]["prompt_id"], stored["current_prompt_id"])
        # Mutated timeline must remain uncommitted when prompt_queue.put fails.
        self.assertEqual(json.loads(stored["base_timeline_json"])["boxes"][0]["seed"], 11)
        self.assertEqual(self.runner._uncommitted_step_mutations, {})

        with mock.patch.object(
            self.runner, "_submit_current_step", wraps=self.runner._submit_current_step
        ) as submit_spy:
            # Strike 1: still active, no re-submit.
            self.assertFalse(await self.runner.tick())
            self.assertEqual(submit_spy.call_count, 0)
            self.assertIn(studio_batches.get_batch(batch["id"])["state"], studio_batches.RUNNING_STATES)

            # Strike 2 (_MISSING_STRIKE_LIMIT): transitions cleanly to paused error state.
            self.assertTrue(await self.runner.tick())
            self.assertEqual(submit_spy.call_count, 0)

        after = studio_batches.get_batch(batch["id"])
        self.assertEqual(after["state"], "paused")
        self.assertEqual(after["pause_reason"], "step_interrupted")
        self.assertIsNone(after["current_prompt_id"])
        self.assertEqual(after["error"]["code"], "removed_from_queue")
        self.assertIn("queue unavailable", after["error"]["message"])
        self.assertIn("queue unavailable", after["error"].get("submit_error", ""))
        self.assertEqual(after["steps"][0]["state"], "failed")
        self.assertIsNone(after["steps"][0]["prompt_id"])
        self.assertEqual(self.runner._submit_errors, {})

    async def test_startup_recovery_and_resume_reset_submitting_step_to_pending(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
            ],
        }
        body = _make_batch_body(
            sequence="seq_rec_submitting",
            timeline_doc=tl,
            steps=[{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"}],
        )
        submitting_row, _ = studio_batches.insert_batch(
            {
                "sequence": "seq_rec_submitting",
                "state": "running",
                "mode": "steps",
                "timeline_node": "1",
                "context_frames": 39,
                "current_index": 0,
                "completed_steps": 0,
                "current_prompt_id": "submitting-pid",
                "steps": [
                    {
                        "index": 0,
                        "kind": "box",
                        "id": "b1",
                        "number": 1,
                        "label": "Clip 1",
                        "state": "submitting",
                        "prompt_id": "submitting-pid",
                        "error": None,
                        "defer_full_video": False,
                    }
                ],
                "graph": {"prompt": body["prompt"], "outputs": ["2"], "workflow": {}},
                "base_timeline": tl,
            }
        )

        fresh_runner = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
        await fresh_runner.recover_on_startup()
        self.assertEqual(len(self.server.prompt_queue.queue), 0)

        rec = studio_batches.get_batch(submitting_row["id"])
        self.assertEqual(rec["state"], "paused")
        self.assertEqual(rec["pause_reason"], "server_restarted")
        self.assertIsNone(rec["current_prompt_id"])
        self.assertEqual(rec["steps"][0]["state"], "pending")
        self.assertIsNone(rec["steps"][0]["prompt_id"])
        self.assertIsNone(rec["steps"][0]["error"])

        # Defensive check: resume_batch also resets a paused batch's submitting step back to pending.
        paused_submitting_row, _ = studio_batches.insert_batch(
            {
                "sequence": "seq_resume_submitting",
                "state": "paused",
                "mode": "steps",
                "timeline_node": "1",
                "context_frames": 39,
                "current_index": 0,
                "completed_steps": 0,
                "current_prompt_id": None,
                "steps": [
                    {
                        "index": 0,
                        "kind": "box",
                        "id": "b1",
                        "number": 1,
                        "label": "Clip 1",
                        "state": "submitting",
                        "prompt_id": "stale-pid",
                        "error": None,
                        "defer_full_video": False,
                    }
                ],
                "graph": {"prompt": body["prompt"], "outputs": ["2"], "workflow": {}},
                "base_timeline": tl,
            }
        )
        resumed = await self.runner.resume_batch(paused_submitting_row["id"])
        self.assertEqual(resumed["state"], "queued")
        self.assertEqual(resumed["steps"][0]["state"], "pending")
        self.assertIsNone(resumed["steps"][0]["prompt_id"])
        self.assertIsNone(resumed["steps"][0]["error"])

    async def test_draft_video_build_forwards_all_chain_settings_and_legacy_fallback(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [{"id": "b1", "frames": 73, "prompt": "c1", "seed": 1}],
        }
        graph = {
            "prompt": {
                "1": {
                    "class_type": "H3C_Timeline",
                    "inputs": {
                        "name": "seq_chain_settings",
                        "width": 1024,
                        "height": ["10", 0],
                        "context_frames": 22,
                        "carry_audio": False,
                        "ref_image_size": "max",
                        "audio_context_frames": 12,
                        "pin_target_audio": ["11", 0],
                        "trigger_words": ["12", 0],
                        "timeline": json.dumps(tl),
                    },
                },
                "10": {"class_type": "PrimitiveInt", "inputs": {"value": 576}},
                "11": {"class_type": "PrimitiveBoolean", "inputs": {"value": True}},
                "12": {"class_type": "PrimitiveString", "inputs": {"value": "hero_tok, studio_lit"}},
            },
            "outputs": ["2"],
            "workflow": {"nodes": []},
        }
        build_calls = []
        cancelled_callbacks = []

        def fake_video_build(req_body, *, cancelled=None):
            build_calls.append(copy.deepcopy(req_body))
            cancelled_callbacks.append(cancelled)
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            self.runner._schedule_draft_video_build(
                {
                    "id": "batch-full-settings",
                    "sequence": "seq_chain_settings",
                    "project_id": "",
                    "timeline_node": "1",
                    "context_frames": 39,
                    "completed_steps": 1,
                    "graph_json": json.dumps(graph),
                    "base_timeline_json": json.dumps(tl),
                }
            )
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )

            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_chain_settings")
            self.assertEqual(build_calls[0]["quality"], "draft")
            self.assertEqual(
                build_calls[0]["settings"],
                {
                    "width": 1024,
                    "height": 576,
                    "context_frames": 22,
                    "carry_audio": False,
                    "ref_image_size": "max",
                    "audio_context_frames": 12,
                    "pin_target_audio": True,
                    "trigger_words": "hero_tok, studio_lit",
                },
            )
            self.assertIsInstance(cancelled_callbacks[0], threading.Event)
            self.assertFalse(cancelled_callbacks[0].is_set())

            # Legacy batch record with no resolvable settings in graph_json falls back to context_frames=39.
            build_calls.clear()
            self.runner._schedule_draft_video_build(
                {
                    "id": "batch-legacy",
                    "sequence": "seq_legacy",
                    "project_id": "",
                    "timeline_node": "1",
                    "context_frames": None,
                    "completed_steps": 1,
                    "graph_json": "{}",
                    "base_timeline_json": json.dumps(tl),
                }
            )
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["settings"], {"context_frames": 39})

            # _resolve_chain_settings handles numeric strings, unresolvable/invalid audio_context_frames -> None,
            # and non-ValueError scalar failures without raising.
            wired_graph = {
                "prompt": {
                    "99": {"class_type": "CustomCompute", "inputs": {}},
                    "1": {
                        "class_type": "H3C_Timeline",
                        "inputs": {
                            "width": 832,
                            "context_frames": "25",
                            "audio_context_frames": ["99", 0],
                        },
                    },
                }
            }
            resolved_wired = studio_batches._resolve_chain_settings(json.dumps(wired_graph), "1")
            self.assertEqual(resolved_wired["width"], 832)
            self.assertEqual(resolved_wired["context_frames"], 25)
            self.assertIn("audio_context_frames", resolved_wired)
            self.assertIsNone(resolved_wired["audio_context_frames"])

            # Numeric string audio_context_frames parses to int; bool / negative / float / invalid -> None.
            for raw_acf, expected_acf in [
                ("16", 16),
                (" 0 ", 0),
                (True, None),
                (False, None),
                (-4, None),
                (1.5, None),
                ("bad", None),
                ("²", None),
                (None, None),
            ]:
                g = {"prompt": {"1": {"class_type": "H3C_Timeline", "inputs": {"audio_context_frames": raw_acf}}}}
                res = studio_batches._resolve_chain_settings(g, "1")
                self.assertIn("audio_context_frames", res)
                self.assertEqual(res["audio_context_frames"], expected_acf, msg=f"raw_acf={raw_acf!r}")

            # Unicode superscripts in context_frames / fallback_context_frames fall back cleanly without ValueError.
            res_unicode_ctx = studio_batches._resolve_chain_settings(
                {"prompt": {"1": {"class_type": "H3C_Timeline", "inputs": {"context_frames": "²"}}}},
                "1",
                fallback_context_frames="³",
            )
            self.assertEqual(res_unicode_ctx["context_frames"], 39)

            # Non-ValueError exceptions from timeline_prepare.scalar are caught cleanly.
            for err_cls in (KeyError, TypeError, AttributeError):
                with mock.patch("h3_continuity.timeline_prepare.scalar", side_effect=err_cls("boom")):
                    g = {
                        "prompt": {
                            "1": {
                                "class_type": "H3C_Timeline",
                                "inputs": {"width": 1024, "audio_context_frames": 12},
                            }
                        }
                    }
                    res = studio_batches._resolve_chain_settings(g, "1")
                    self.assertEqual(res, {"audio_context_frames": None, "context_frames": 39})

    async def test_draft_video_build_passes_event_compatible_with_real_check_cancelled(self):
        from h3_continuity import takes, timeline_node

        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [{"id": "b1", "frames": 73, "prompt": "c1", "seed": 1}],
        }
        seen_events = []
        started = threading.Event()
        raised_cancelled = threading.Event()

        def fake_video_build(req_body, *, cancelled=None):
            self.assertIsInstance(cancelled, threading.Event)
            seen_events.append(cancelled)
            # Call the real timeline_node._check_cancelled (would raise AttributeError if bound method was passed).
            timeline_node._check_cancelled(cancelled)
            if req_body["name"] == "seq_real_cancel":
                started.set()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    try:
                        timeline_node._check_cancelled(cancelled)
                    except takes.RequestCancelled:
                        raised_cancelled.set()
                        raise
                    time.sleep(0.01)
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            # 1) Normal run with unset Event succeeds through real _check_cancelled.
            self.runner._schedule_draft_video_build(
                {
                    "id": "batch-real-ok",
                    "sequence": "seq_real_ok",
                    "project_id": "",
                    "timeline_node": "1",
                    "context_frames": 39,
                    "completed_steps": 1,
                    "graph_json": "{}",
                    "base_timeline_json": json.dumps(tl),
                }
            )
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(seen_events), 1)
            self.assertFalse(seen_events[0].is_set())

            # 2) Cancelled run raises real takes.RequestCancelled and is caught cleanly.
            self.runner._schedule_draft_video_build(
                {
                    "id": "batch-real-cancel",
                    "sequence": "seq_real_cancel",
                    "project_id": "",
                    "timeline_node": "1",
                    "context_frames": 39,
                    "completed_steps": 1,
                    "graph_json": "{}",
                    "base_timeline_json": json.dumps(tl),
                }
            )
            self.assertTrue(await asyncio.to_thread(started.wait, 2.0))
            tasks = self.runner._cancel_draft_tasks("seq_real_cancel")
            self.assertTrue(tasks)
            await self.runner._await_draft_tasks_shielded(tasks)
            self.assertTrue(raised_cancelled.is_set())
            self.assertNotIn("seq_real_cancel", self.runner._draft_tasks)

    async def test_skip_failed_on_final_step_schedules_draft_build_when_completed_steps_positive(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]
        body = _make_batch_body(sequence="seq_skip_final", timeline_doc=tl, steps=steps)
        body["prompt"]["1"]["inputs"]["width"] = 1024
        body["prompt"]["1"]["inputs"]["pin_target_audio"] = True
        body["prompt"]["1"]["inputs"]["trigger_words"] = "neon_tok"

        build_calls = []

        def fake_video_build(req_body, *, cancelled=None):
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            batch, _ = await self.runner.create_batch(body)
            pid0 = batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())

            # Fail final step (Step 1) -> pauses and runs pause-triggered draft build.
            step1_batch = studio_batches.get_batch(batch["id"])
            pid1 = step1_batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid1)
            self.server.prompt_queue.complete_prompt(
                pid1,
                status_str="error",
                completed=False,
                messages=[["execution_error", {"exception_message": "Final clip failed"}]],
            )
            self.assertTrue(await self.runner.tick())
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            build_calls.clear()

            # Skipping the final step marks batch succeeded and schedules a draft build because completed_steps == 1.
            finished = await self.runner.resume_batch(batch["id"], skip_failed=True)
            self.assertEqual(finished["state"], "succeeded")
            self.assertEqual(finished["completed_steps"], 1)
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )

            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_skip_final")
            self.assertEqual(build_calls[0]["quality"], "draft")
            self.assertEqual(build_calls[0]["settings"]["width"], 1024)
            self.assertEqual(build_calls[0]["settings"]["pin_target_audio"], True)
            self.assertEqual(build_calls[0]["settings"]["trigger_words"], "neon_tok")

    async def test_pause_batch_and_tick_running_pending_delete_schedule_draft_build(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]
        build_calls = []

        def fake_video_build(req_body, *, cancelled=None):
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            # 1) pause_batch pending-delete with completed_steps == 1 -> schedules draft build with full settings.
            body1 = _make_batch_body(sequence="seq_pause_pd", timeline_doc=tl, steps=steps)
            body1["prompt"]["1"]["inputs"]["audio_context_frames"] = 17
            body1["prompt"]["1"]["inputs"]["trigger_words"] = "pause_tok"
            b1, _ = await self.runner.create_batch(body1)
            pid0 = b1["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())
            # Step 1 is now pending in prompt_queue.
            paused1 = await self.runner.pause_batch(b1["id"])
            self.assertEqual(paused1["state"], "paused")
            self.assertEqual(paused1["completed_steps"], 1)
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_pause_pd")
            self.assertEqual(build_calls[0]["settings"]["audio_context_frames"], 17)
            self.assertEqual(build_calls[0]["settings"]["trigger_words"], "pause_tok")

            # 2) pause_batch idle (running with no current_prompt_id) and completed_steps == 1 -> schedules draft build.
            build_calls.clear()
            studio_batches.update_batch(b1["id"], {"state": "running", "current_prompt_id": None})
            paused_idle = await self.runner.pause_batch(b1["id"])
            self.assertEqual(paused_idle["state"], "paused")
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_pause_pd")

            # 3) _tick_running pending-delete with pause_requested=True and completed_steps == 1 -> schedules draft build.
            build_calls.clear()
            body2 = _make_batch_body(sequence="seq_tick_pd", timeline_doc=tl, steps=steps)
            body2["prompt"]["1"]["inputs"]["pin_target_audio"] = True
            b2, _ = await self.runner.create_batch(body2)
            pid2_0 = b2["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid2_0)
            self.server.prompt_queue.complete_prompt(pid2_0)
            self.assertTrue(await self.runner.tick())
            studio_batches.update_batch(b2["id"], {"pause_requested": True})
            self.assertTrue(await self.runner.tick())
            paused2 = studio_batches.get_batch(b2["id"])
            self.assertEqual(paused2["state"], "paused")
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_tick_pd")
            self.assertEqual(build_calls[0]["settings"]["pin_target_audio"], True)

            # 4) Pending-delete pause with completed_steps == 0 -> does NOT schedule draft build.
            build_calls.clear()
            b3, _ = await self.runner.create_batch(_make_batch_body(sequence="seq_pause_zero", timeline_doc=tl, steps=steps))
            paused3 = await self.runner.pause_batch(b3["id"])
            self.assertEqual(paused3["state"], "paused")
            self.assertEqual(paused3["completed_steps"], 0)
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(build_calls, [])

    async def test_resume_batch_cancels_and_awaits_active_draft_build_outside_lock(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]
        body = _make_batch_body(sequence="seq_resume_cancel", timeline_doc=tl, steps=steps)

        started = threading.Event()
        observed_cancelled = []
        observed_lock_during_cancel = []
        exited = threading.Event()

        def blocking_video_build(req_body, *, cancelled=None):
            self.assertIsInstance(cancelled, threading.Event)
            started.set()
            deadline = time.monotonic() + 5.0
            while not cancelled.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            observed_cancelled.append(cancelled.is_set())
            observed_lock_during_cancel.append(self.runner._lock.locked())
            exited.set()
            return {"ok": False, "error": "cancelled"}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=blocking_video_build):
            batch, _ = await self.runner.create_batch(body)
            pid0 = batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())

            # Pause pending Step 1 -> starts background draft build for seq_resume_cancel.
            paused = await self.runner.pause_batch(batch["id"])
            self.assertEqual(paused["state"], "paused")
            self.assertIn("seq_resume_cancel", self.runner._draft_tasks)
            self.assertTrue(await asyncio.to_thread(started.wait, 2.0))

            # Resume while draft build is active -> cancels, releases lock while awaiting, and finishes before returning.
            resumed = await self.runner.resume_batch(batch["id"])
            self.assertEqual(resumed["state"], "queued")
            self.assertTrue(exited.is_set())
            self.assertEqual(observed_cancelled, [True])
            self.assertEqual(observed_lock_during_cancel, [False])
            self.assertNotIn("seq_resume_cancel", self.runner._draft_tasks)

    async def test_close_cancels_and_awaits_all_tracked_draft_tasks_cleanly(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [{"id": "b1", "frames": 73, "prompt": "c1", "seed": 1}],
        }
        started_a = threading.Event()
        started_b = threading.Event()
        cancelled_seqs = []

        def blocking_video_build(req_body, *, cancelled=None):
            self.assertIsInstance(cancelled, threading.Event)
            if req_body["name"] == "seq_close_a":
                started_a.set()
            else:
                started_b.set()
            deadline = time.monotonic() + 5.0
            while not cancelled.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            if cancelled.is_set():
                cancelled_seqs.append(req_body["name"])
            return {"ok": False, "error": "cancelled"}

        runner = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=blocking_video_build):
            for seq in ("seq_close_a", "seq_close_b"):
                runner._schedule_draft_video_build(
                    {
                        "id": f"batch-{seq}",
                        "sequence": seq,
                        "project_id": "",
                        "timeline_node": "1",
                        "context_frames": 39,
                        "completed_steps": 1,
                        "graph_json": "{}",
                        "base_timeline_json": json.dumps(tl),
                    }
                )
            self.assertEqual(set(runner._draft_tasks.keys()), {"seq_close_a", "seq_close_b"})
            tasks = [t for entries in runner._draft_tasks.values() for t, _ in entries]
            self.assertTrue(await asyncio.to_thread(started_a.wait, 2.0))
            self.assertTrue(await asyncio.to_thread(started_b.wait, 2.0))

            await runner.close()
            self.assertEqual(runner._draft_tasks, {})
            self.assertTrue(all(t.done() for t in tasks))
            self.assertEqual(set(cancelled_seqs), {"seq_close_a", "seq_close_b"})

    async def test_draft_build_serialization_t1_t2_t3_and_resume_close_races(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]

        # 1) T1 -> T2 -> T3 on the same sequence: T1 exits completely before T3 starts, T2 never runs build.
        t1_started = threading.Event()
        t1_release = threading.Event()
        t1_exited = threading.Event()
        events_log = []
        active_builds = 0
        max_concurrent = 0
        lock = threading.Lock()

        def t123_build(req_body, *, cancelled=None):
            nonlocal active_builds, max_concurrent
            self.assertIsInstance(cancelled, threading.Event)
            tag = req_body["settings"].get("trigger_words", "")
            with lock:
                active_builds += 1
                max_concurrent = max(max_concurrent, active_builds)
                events_log.append(f"start:{tag}")
            try:
                if tag == "t1":
                    t1_started.set()
                    t1_release.wait(2.0)
                    t1_exited.set()
                return {"ok": True}
            finally:
                with lock:
                    events_log.append(f"end:{tag}")
                    active_builds -= 1

        def _batch_dict(seq: str, tag: str) -> dict:
            return {
                "id": f"batch-{tag}",
                "sequence": seq,
                "project_id": "",
                "timeline_node": "1",
                "context_frames": 39,
                "completed_steps": 1,
                "graph_json": json.dumps({"prompt": {"1": {"class_type": "H3C_Timeline", "inputs": {"trigger_words": tag}}}}),
                "base_timeline_json": json.dumps(tl),
            }

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=t123_build):
            self.runner._schedule_draft_video_build(_batch_dict("seq_t123", "t1"))
            self.assertTrue(await asyncio.to_thread(t1_started.wait, 2.0))
            self.runner._schedule_draft_video_build(_batch_dict("seq_t123", "t2"))
            await asyncio.sleep(0.02)
            self.runner._schedule_draft_video_build(_batch_dict("seq_t123", "t3"))
            await asyncio.sleep(0.02)
            # While T1 is still running, T3 must NOT have started yet.
            self.assertEqual(events_log, ["start:t1"])
            t1_release.set()
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(max_concurrent, 1)
            self.assertEqual(events_log, ["start:t1", "end:t1", "start:t3", "end:t3"])
            self.assertNotIn("seq_t123", self.runner._draft_tasks)

        # 2) T1 -> T2 -> close(): close() must not return until T1's worker thread has exited.
        t1_started.clear()
        t1_release.clear()
        t1_exited.clear()
        events_log.clear()
        runner2 = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=t123_build):
            runner2._schedule_draft_video_build(_batch_dict("seq_t12_close", "t1"))
            self.assertTrue(await asyncio.to_thread(t1_started.wait, 2.0))
            runner2._schedule_draft_video_build(_batch_dict("seq_t12_close", "t2"))
            await asyncio.sleep(0.02)
            close_task = asyncio.create_task(runner2.close())
            await asyncio.sleep(0.05)
            self.assertFalse(close_task.done(), "close() returned while T1 worker thread was still running")
            t1_release.set()
            await close_task
            self.assertTrue(t1_exited.is_set())
            self.assertEqual(events_log, ["start:t1", "end:t1"])
            self.assertEqual(runner2._draft_tasks, {})

        # 3) T1 -> T2 -> resume_batch and concurrent resume_batch + close() both wait for T1 worker thread.
        t1_started.clear()
        t1_release.clear()
        t1_exited.clear()
        events_log.clear()
        runner3 = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=t123_build):
            body = _make_batch_body(sequence="seq_race_rc", timeline_doc=tl, steps=steps)
            body["prompt"]["1"]["inputs"]["trigger_words"] = "t1"
            batch, _ = await runner3.create_batch(body)
            pid0 = batch["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await runner3.tick())
            paused = await runner3.pause_batch(batch["id"])
            self.assertEqual(paused["state"], "paused")
            self.assertTrue(await asyncio.to_thread(t1_started.wait, 2.0))
            # Queue replacement T2 behind T1, then concurrently invoke resume_batch and close().
            runner3._schedule_draft_video_build(_batch_dict("seq_race_rc", "t2"))
            await asyncio.sleep(0.02)
            resume_task = asyncio.create_task(runner3.resume_batch(batch["id"]))
            await asyncio.sleep(0.02)
            close_task = asyncio.create_task(runner3.close())
            await asyncio.sleep(0.05)
            self.assertFalse(resume_task.done(), "resume_batch returned while T1 worker thread was still running")
            self.assertFalse(close_task.done(), "close() returned while T1 worker thread was still running")
            t1_release.set()
            resumed, _ = await asyncio.gather(resume_task, close_task)
            self.assertEqual(resumed["state"], "queued")
            self.assertTrue(t1_exited.is_set())
            self.assertEqual(events_log, ["start:t1", "end:t1"])
            self.assertEqual(runner3._draft_tasks, {})

    async def test_create_batch_cancels_and_awaits_active_draft_build_after_validation(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [{"id": "b1", "frames": 73, "prompt": "c1", "seed": 1}],
        }
        steps = [{"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"}]
        started = threading.Event()
        release = threading.Event()
        exited = threading.Event()
        observed_cancelled = []

        def blocking_build(req_body, *, cancelled=None):
            self.assertIsInstance(cancelled, threading.Event)
            started.set()
            deadline = time.monotonic() + 5.0
            while not cancelled.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            observed_cancelled.append(cancelled.is_set())
            release.wait(2.0)
            exited.set()
            return {"ok": False, "error": "cancelled"}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=blocking_build):
            self.runner._schedule_draft_video_build(
                {
                    "id": "batch-old-draft",
                    "sequence": "seq_create_cancel",
                    "project_id": "",
                    "timeline_node": "1",
                    "context_frames": 39,
                    "completed_steps": 1,
                    "graph_json": "{}",
                    "base_timeline_json": json.dumps(tl),
                }
            )
            self.assertTrue(await asyncio.to_thread(started.wait, 2.0))

            # Invalid create_batch fails Step 0 validation WITHOUT cancelling the active draft build.
            bad_body = _make_batch_body(
                sequence="seq_create_cancel",
                timeline_doc=tl,
                steps=[{"kind": "box", "id": "missing_box", "number": 1, "label": "Missing"}],
            )
            with self.assertRaises(studio_batches.BatchError):
                await self.runner.create_batch(bad_body)
            self.assertIn("seq_create_cancel", self.runner._draft_tasks)
            self.assertTrue(all(not ev.is_set() for _, ev in self.runner._draft_tasks["seq_create_cancel"]))

            # Valid create_batch cancels and awaits the active draft build before inserting/starting the batch.
            good_body = _make_batch_body(sequence="seq_create_cancel", timeline_doc=tl, steps=steps)
            create_task = asyncio.create_task(self.runner.create_batch(good_body))
            await asyncio.sleep(0.05)
            self.assertFalse(create_task.done(), "create_batch returned before active draft build exited")
            self.assertEqual(observed_cancelled, [True])
            release.set()
            created, is_new = await create_task
            self.assertTrue(is_new)
            self.assertTrue(exited.is_set())
            self.assertEqual(created["sequence"], "seq_create_cancel")
            self.assertNotIn("seq_create_cancel", self.runner._draft_tasks)

    async def test_remaining_pause_and_unrendered_early_completion_schedule_draft_build(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]
        build_calls = []

        def fake_video_build(req_body, *, cancelled=None):
            self.assertIsInstance(cancelled, threading.Event)
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            # 1) Graceful pause after step completion (_tick_running with pause_requested=True).
            body1 = _make_batch_body(sequence="seq_graceful_pause", timeline_doc=tl, steps=steps)
            body1["prompt"]["1"]["inputs"]["trigger_words"] = "graceful_tok"
            b1, _ = await self.runner.create_batch(body1)
            pid0 = b1["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid0)
            await self.runner.pause_batch(b1["id"], immediate=False)
            self.server.prompt_queue.complete_prompt(pid0)
            self.assertTrue(await self.runner.tick())
            paused1 = studio_batches.get_batch(b1["id"])
            self.assertEqual(paused1["state"], "paused")
            self.assertEqual(paused1["completed_steps"], 1)
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_graceful_pause")
            self.assertEqual(build_calls[0]["settings"]["trigger_words"], "graceful_tok")

            # 2) Immediate-pause interrupt (_handle_interrupted with pause_requested=True after 1 completed step).
            build_calls.clear()
            body2 = _make_batch_body(sequence="seq_immediate_pause", timeline_doc=tl, steps=steps)
            body2["prompt"]["1"]["inputs"]["trigger_words"] = "imm_tok"
            b2, _ = await self.runner.create_batch(body2)
            pid2_0 = b2["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid2_0)
            self.server.prompt_queue.complete_prompt(pid2_0)
            self.assertTrue(await self.runner.tick())
            step1_b2 = studio_batches.get_batch(b2["id"])
            pid2_1 = step1_b2["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid2_1)
            await self.runner.pause_batch(b2["id"], immediate=True)
            self.server.prompt_queue.complete_prompt(
                pid2_1,
                status_str="error",
                completed=False,
                messages=[["execution_interrupted", {}]],
            )
            self.assertTrue(await self.runner.tick())
            paused2 = studio_batches.get_batch(b2["id"])
            self.assertEqual(paused2["state"], "paused")
            self.assertEqual(paused2["pause_reason"], "user_paused")
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_immediate_pause")
            self.assertEqual(build_calls[0]["settings"]["trigger_words"], "imm_tok")

            # 3) Missing-prompt user pause (_tick_running missing prompt with pause_requested=True).
            build_calls.clear()
            studio_batches.update_batch(
                b2["id"],
                {"state": "running", "current_prompt_id": "gone-prompt-id", "pause_requested": True},
            )
            for _ in range(studio_batches._MISSING_STRIKE_LIMIT):
                await self.runner.tick()
            paused3 = studio_batches.get_batch(b2["id"])
            self.assertEqual(paused3["state"], "paused")
            self.assertEqual(paused3["pause_reason"], "user_paused")
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_immediate_pause")

            # 4) _tick_once queued pause_requested with completed_steps > 0.
            build_calls.clear()
            studio_batches.update_batch(
                b2["id"],
                {"state": "queued", "current_prompt_id": None, "pause_requested": True},
            )
            self.assertTrue(await self.runner.tick())
            paused4 = studio_batches.get_batch(b2["id"])
            self.assertEqual(paused4["state"], "paused")
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )
            self.assertEqual(len(build_calls), 1)
            self.assertEqual(build_calls[0]["name"], "seq_immediate_pause")

            # 5) _submit_current_step empty remaining in unrendered mode after completed_steps > 0.
            build_calls.clear()
            unrendered_body = _make_batch_body(
                sequence="seq_unrendered_early",
                timeline_doc=tl,
                steps=[{"kind": "next", "label": "Next 1"}, {"kind": "next", "label": "Next 2"}],
                mode="unrendered",
            )
            unrendered_body["prompt"]["1"]["inputs"]["trigger_words"] = "unr_tok"
            plan_two = {
                "steps": [
                    {"role": "unrendered", "kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                    {"role": "unrendered", "kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
                ],
                "box_meta": {},
            }
            plan_empty = {"steps": [], "box_meta": {}}
            plan_iter = iter([plan_two, plan_two, plan_empty])

            def fake_plan(*_args, **_kwargs):
                return next(plan_iter)

            with mock.patch.object(self.runner, "_request_batch_plan", side_effect=fake_plan):
                b_unr, _ = await self.runner.create_batch(unrendered_body)
                pid_u0 = b_unr["current_prompt_id"]
                self.server.prompt_queue.start_prompt(pid_u0)
                self.server.prompt_queue.complete_prompt(pid_u0)
                self.assertTrue(await self.runner.tick())
                done_unr = studio_batches.get_batch(b_unr["id"])
                self.assertEqual(done_unr["state"], "succeeded")
                self.assertEqual(done_unr["completed_steps"], 1)
                if self.runner._draft_tasks:
                    await asyncio.gather(
                        *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                    )
                self.assertEqual(len(build_calls), 1)
                self.assertEqual(build_calls[0]["name"], "seq_unrendered_early")
                self.assertEqual(build_calls[0]["settings"]["trigger_words"], "unr_tok")

    async def test_same_tick_unstarted_draft_cancellation_does_not_orphan_active_worker(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]

        t1_started = threading.Event()
        t1_release = threading.Event()
        t1_exited = threading.Event()
        events_log = []
        active_builds = 0
        max_concurrent = 0
        lock = threading.Lock()

        def tracked_build(req_body, *, cancelled=None):
            nonlocal active_builds, max_concurrent
            self.assertIsInstance(cancelled, threading.Event)
            tag = req_body["settings"].get("trigger_words", "")
            with lock:
                active_builds += 1
                max_concurrent = max(max_concurrent, active_builds)
                events_log.append(f"start:{tag}")
            try:
                if tag == "t1":
                    t1_started.set()
                    t1_release.wait(2.0)
                    t1_exited.set()
                return {"ok": True}
            finally:
                with lock:
                    events_log.append(f"end:{tag}")
                    active_builds -= 1

        def _batch_dict(seq: str, tag: str) -> dict:
            return {
                "id": f"batch-same-tick-{tag}",
                "sequence": seq,
                "project_id": "",
                "timeline_node": "1",
                "context_frames": 39,
                "completed_steps": 1,
                "graph_json": json.dumps({"prompt": {"1": {"class_type": "H3C_Timeline", "inputs": {"trigger_words": tag}}}}),
                "base_timeline_json": json.dumps(tl),
            }

        def _reset_state() -> None:
            nonlocal active_builds, max_concurrent
            t1_started.clear()
            t1_release.clear()
            t1_exited.clear()
            events_log.clear()
            active_builds = 0
            max_concurrent = 0

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=tracked_build):
            # 1) Same-tick T1 -> T2 -> T3 (no yield between scheduling T2 and T3).
            _reset_state()
            self.runner._schedule_draft_video_build(_batch_dict("seq_same_t123", "t1"))
            self.assertTrue(await asyncio.to_thread(t1_started.wait, 2.0))
            self.runner._schedule_draft_video_build(_batch_dict("seq_same_t123", "t2"))
            self.runner._schedule_draft_video_build(_batch_dict("seq_same_t123", "t3"))
            await asyncio.sleep(0.05)
            self.assertEqual(events_log, ["start:t1"], "T3 started concurrently while T1 was still active")
            t1_release.set()
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries)),
                    return_exceptions=True,
                )
            self.assertEqual(max_concurrent, 1)
            self.assertEqual(events_log, ["start:t1", "end:t1", "start:t3", "end:t3"])
            self.assertNotIn("seq_same_t123", self.runner._draft_tasks)

            # 2) Same-tick T1 -> T2 -> close() (no yield between scheduling T2 and close()).
            _reset_state()
            runner_close = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
            runner_close._schedule_draft_video_build(_batch_dict("seq_same_close", "t1"))
            self.assertTrue(await asyncio.to_thread(t1_started.wait, 2.0))
            runner_close._schedule_draft_video_build(_batch_dict("seq_same_close", "t2"))
            close_task = asyncio.create_task(runner_close.close())
            await asyncio.sleep(0.05)
            self.assertFalse(close_task.done(), "close() returned while T1 worker thread was still running")
            t1_release.set()
            await close_task
            self.assertTrue(t1_exited.is_set())
            self.assertEqual(events_log, ["start:t1", "end:t1"])
            self.assertEqual(runner_close._draft_tasks, {})

            # 3) Same-tick T1 -> T2 -> resume_batch() (no yield between scheduling T2 and resume_batch()).
            _reset_state()
            runner_resume = studio_batches.StudioBatchRunner(self.server, validator=self.validator)
            body_r = _make_batch_body(sequence="seq_same_resume", timeline_doc=tl, steps=steps)
            body_r["prompt"]["1"]["inputs"]["trigger_words"] = "t1"
            b_r, _ = await runner_resume.create_batch(body_r)
            pid_r0 = b_r["current_prompt_id"]
            self.server.prompt_queue.start_prompt(pid_r0)
            self.server.prompt_queue.complete_prompt(pid_r0)
            self.assertTrue(await runner_resume.tick())
            paused_r = await runner_resume.pause_batch(b_r["id"])
            self.assertEqual(paused_r["state"], "paused")
            self.assertTrue(await asyncio.to_thread(t1_started.wait, 2.0))
            runner_resume._schedule_draft_video_build(_batch_dict("seq_same_resume", "t2"))
            resume_task = asyncio.create_task(runner_resume.resume_batch(b_r["id"]))
            await asyncio.sleep(0.05)
            self.assertFalse(resume_task.done(), "resume_batch() returned while T1 worker thread was still running")
            t1_release.set()
            resumed_r = await resume_task
            self.assertEqual(resumed_r["state"], "queued")
            self.assertTrue(t1_exited.is_set())
            self.assertEqual(events_log, ["start:t1", "end:t1"])
            self.assertEqual(runner_resume._draft_tasks, {})
            await runner_resume.close()

            # 4) Same-tick T1 -> T2 -> create_batch() (no yield between scheduling T2 and create_batch()).
            _reset_state()
            self.runner._schedule_draft_video_build(_batch_dict("seq_same_create", "t1"))
            self.assertTrue(await asyncio.to_thread(t1_started.wait, 2.0))
            good_body = _make_batch_body(sequence="seq_same_create", timeline_doc=tl, steps=steps[:1])
            self.runner._schedule_draft_video_build(_batch_dict("seq_same_create", "t2"))
            create_task = asyncio.create_task(self.runner.create_batch(good_body))
            await asyncio.sleep(0.05)
            self.assertFalse(create_task.done(), "create_batch() returned while T1 worker thread was still running")
            t1_release.set()
            created_c, is_new = await create_task
            self.assertTrue(is_new)
            self.assertEqual(created_c["sequence"], "seq_same_create")
            self.assertTrue(t1_exited.is_set())
            self.assertEqual(events_log, ["start:t1", "end:t1"])
            self.assertNotIn("seq_same_create", self.runner._draft_tasks)

    async def test_cancel_batch_defers_when_prompt_in_history_commits_mutations_and_builds_draft_video(self):
        pid = "proj_cancel_history"
        seq = "seq_cancel_history"
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 11, "seed_mode": "randomize"},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 22, "seed_mode": "fixed"},
            ],
        }
        project_store.save_current(pid, title="Cancel History", sequence=seq, timeline=tl)
        body = _make_batch_body(
            sequence=seq,
            project_id=pid,
            timeline_doc=tl,
            steps=[
                {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
                {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
            ],
        )

        orig_update = studio_batches.update_batch
        update_calls = 0

        def fail_second_update(batch_id, updates, *, prune_terminal=False):
            nonlocal update_calls
            update_calls += 1
            if update_calls == 2:
                raise sqlite3.OperationalError("database is locked")
            return orig_update(batch_id, updates, prune_terminal=prune_terminal)

        with mock.patch.object(studio_batches, "update_batch", side_effect=fail_second_update):
            batch, created = await self.runner.create_batch(body)

        self.assertTrue(created)
        prompt_row0 = self.server.prompt_queue.put_calls[-1]
        pid0 = prompt_row0[1]
        rendered_seed0 = json.loads(prompt_row0[2]["1"]["inputs"]["timeline"])["boxes"][0]["seed"]
        self.assertNotEqual(rendered_seed0, 11)
        self.assertIn((batch["id"], 0, pid0), self.runner._uncommitted_step_mutations)

        # Prompt finishes and enters history before cancel_batch runs.
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(pid0, status_str="success", completed=True)

        build_calls = []

        def fake_video_build(req_body, *, cancelled=None):
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        captured_updates = []

        def record_update(batch_id, updates, *, prune_terminal=False):
            captured_updates.append((batch_id, copy.deepcopy(updates), prune_terminal))
            return orig_update(batch_id, updates, prune_terminal=prune_terminal)

        with (
            mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build),
            mock.patch.object(studio_batches, "update_batch", side_effect=record_update),
        ):
            deferred = await self.runner.cancel_batch(batch["id"])
            self.assertNotEqual(deferred["state"], "cancelled")
            self.assertTrue(deferred["cancel_requested"])
            self.assertFalse(deferred["pause_requested"])
            self.assertEqual(deferred["current_prompt_id"], pid0)
            self.assertIn((batch["id"], 0, pid0), self.runner._uncommitted_step_mutations)

            # Next tick reconciles history completion, commits stashed mutations, builds draft video, and cancels.
            self.assertTrue(await self.runner.tick())
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )

        final = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(final["state"], "cancelled")
        self.assertEqual(final["completed_steps"], 1)
        self.assertEqual(final["current_index"], 1)
        self.assertIsNone(final["current_prompt_id"])
        self.assertFalse(final["cancel_requested"])
        self.assertEqual(final["steps"][0]["state"], "succeeded")
        self.assertEqual(final["graph_json"], "{}")
        cancel_update_payloads = [u for _, u, _ in captured_updates if u.get("state") == "cancelled"]
        self.assertEqual(len(cancel_update_payloads), 1)
        self.assertEqual(
            json.loads(cancel_update_payloads[0]["base_timeline_json"])["boxes"][0]["seed"],
            rendered_seed0,
        )
        self.assertEqual(project_store.load_current(pid)["timeline"]["boxes"][0]["seed"], rendered_seed0)
        self.assertEqual(self.runner._uncommitted_step_mutations, {})

        step_completed_events = [
            data
            for event, data, _ in self.server.events
            if event == "h3c-batch-updated"
            and data.get("batch_id") == batch["id"]
            and data.get("step_completed") is True
        ]
        self.assertEqual(len(step_completed_events), 1)
        self.assertEqual(step_completed_events[0]["state"], "cancelled")
        self.assertEqual(step_completed_events[0]["completed_steps"], 1)

        self.assertEqual(len(build_calls), 1)
        self.assertEqual(build_calls[0]["name"], seq)
        self.assertEqual(build_calls[0]["quality"], "draft")
        self.assertEqual(json.loads(build_calls[0]["timeline"])["boxes"][0]["seed"], rendered_seed0)

    async def test_cancel_batch_defers_when_pending_delete_fails_and_retries_until_missing(self):
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]

        # 1) When delete_queue_item fails, cancel_batch defers and _tick_running retries until removed.
        batch, _ = await self.runner.create_batch(
            _make_batch_body(sequence="seq_cancel_pending_retry", timeline_doc=tl, steps=steps)
        )
        pid0 = batch["current_prompt_id"]
        self.assertEqual([r[1] for r in self.server.prompt_queue.queue], [pid0])

        orig_delete = self.server.prompt_queue.delete_queue_item
        delete_attempts = 0

        def flaky_delete(predicate):
            nonlocal delete_attempts
            delete_attempts += 1
            if delete_attempts <= 2:
                return False
            return orig_delete(predicate)

        with mock.patch.object(self.server.prompt_queue, "delete_queue_item", side_effect=flaky_delete):
            deferred = await self.runner.cancel_batch(batch["id"])
            self.assertEqual(deferred["state"], "running")
            self.assertTrue(deferred["cancel_requested"])
            self.assertFalse(deferred["pause_requested"])
            self.assertEqual(deferred["current_prompt_id"], pid0)
            self.assertEqual([r[1] for r in self.server.prompt_queue.queue], [pid0])

            # Tick 1: delete_queue_item still fails -> remains tracked with cancel_requested=True.
            self.assertFalse(await self.runner.tick())
            still_pending = studio_batches.get_batch(batch["id"])
            self.assertEqual(still_pending["state"], "running")
            self.assertTrue(still_pending["cancel_requested"])
            self.assertEqual(still_pending["current_prompt_id"], pid0)
            self.assertEqual([r[1] for r in self.server.prompt_queue.queue], [pid0])

            # Tick 2: delete_queue_item succeeds (after_state == "missing") -> transitions to cancelled.
            self.assertTrue(await self.runner.tick())

        self.assertEqual(delete_attempts, 3)
        self.assertEqual(self.server.prompt_queue.queue, [])
        cancelled = studio_batches.get_batch(batch["id"])
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertIsNone(cancelled["current_prompt_id"])
        self.assertFalse(cancelled["cancel_requested"])
        self.assertEqual(cancelled["steps"][0]["state"], "cancelled")

        # 2) When delete_queue_item succeeds immediately (after_state == "missing"), cancel_batch transitions immediately.
        batch_imm, _ = await self.runner.create_batch(
            _make_batch_body(sequence="seq_cancel_pending_immediate", timeline_doc=tl, steps=steps)
        )
        pid_imm = batch_imm["current_prompt_id"]
        immediate = await self.runner.cancel_batch(batch_imm["id"])
        self.assertEqual(immediate["state"], "cancelled")
        self.assertIsNone(immediate["current_prompt_id"])
        self.assertFalse(immediate["cancel_requested"])
        self.assertIn(pid_imm, self.server.prompt_queue.deleted_ids)
        self.assertEqual(self.server.prompt_queue.queue, [])

    async def test_cancel_batch_on_history_execution_error_cancels_and_preserves_step_diagnostics(self):
        seq = "seq_cancel_history_error"
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]

        batch, _ = await self.runner.create_batch(_make_batch_body(sequence=seq, timeline_doc=tl, steps=steps))
        pid0 = batch["current_prompt_id"]
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(pid0, status_str="success", completed=True)
        self.assertTrue(await self.runner.tick())

        running = studio_batches.get_batch(batch["id"])
        pid1 = running["current_prompt_id"]
        self.assertEqual(running["completed_steps"], 1)
        self.assertEqual(running["current_index"], 1)

        # Step 1 errors into history before cancel_batch is invoked.
        self.server.prompt_queue.start_prompt(pid1)
        self.server.prompt_queue.complete_prompt(
            pid1,
            status_str="error",
            completed=False,
            messages=[
                [
                    "execution_error",
                    {
                        "node_id": "1",
                        "node_type": "H3C_Timeline",
                        "exception_type": "RuntimeError",
                        "exception_message": "CUDA OOM on step 2",
                    },
                ]
            ],
        )

        build_calls = []

        def fake_video_build(req_body, *, cancelled=None):
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            deferred = await self.runner.cancel_batch(batch["id"])
            self.assertEqual(deferred["state"], "running")
            self.assertTrue(deferred["cancel_requested"])
            self.assertFalse(deferred["pause_requested"])
            self.assertEqual(deferred["current_prompt_id"], pid1)

            self.assertTrue(await self.runner.tick())
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )

        final = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(final["state"], "cancelled")
        self.assertIsNone(final["current_prompt_id"])
        self.assertFalse(final["pause_requested"])
        self.assertFalse(final["cancel_requested"])
        self.assertEqual(final["pause_reason"], "")
        self.assertEqual(final["error"], {"code": "cancelled", "message": "Batch cancelled.", "step_index": 1})
        self.assertEqual(final["graph_json"], "{}")
        self.assertEqual(final["steps"][1]["state"], "failed")
        self.assertEqual(final["steps"][1]["error"]["code"], "execution_error")
        self.assertIn("CUDA OOM on step 2", final["steps"][1]["error"]["message"])

        cancel_events = [
            data
            for event, data, _ in self.server.events
            if event == "h3c-batch-updated"
            and data.get("batch_id") == batch["id"]
            and data.get("state") == "cancelled"
        ]
        self.assertEqual(len(cancel_events), 1)
        self.assertFalse(cancel_events[0]["step_completed"])
        self.assertEqual(len(build_calls), 1)
        self.assertEqual(build_calls[0]["name"], seq)

        # Sequence is no longer locked in ACTIVE_STATES (no 409 sequence_batch_active).
        next_batch, created = await self.runner.create_batch(
            _make_batch_body(sequence=seq, timeline_doc=tl, steps=steps[:1])
        )
        self.assertTrue(created)
        self.assertEqual(next_batch["state"], "running")

    async def test_cancel_batch_on_unrecognized_history_entry_cancels_without_livelock(self):
        seq = "seq_cancel_unrecognized_history"
        tl = {
            "version": 1,
            "prompt": "story",
            "boxes": [
                {"id": "b1", "frames": 73, "prompt": "c1", "seed": 1},
                {"id": "b2", "frames": 73, "cut": True, "prompt": "c2", "seed": 2},
            ],
        }
        steps = [
            {"kind": "box", "id": "b1", "number": 1, "label": "Clip 1"},
            {"kind": "box", "id": "b2", "number": 2, "label": "Clip 2"},
        ]

        batch, _ = await self.runner.create_batch(_make_batch_body(sequence=seq, timeline_doc=tl, steps=steps))
        pid0 = batch["current_prompt_id"]
        self.server.prompt_queue.start_prompt(pid0)
        self.server.prompt_queue.complete_prompt(pid0, status_str="success", completed=True)
        self.assertTrue(await self.runner.tick())

        running = studio_batches.get_batch(batch["id"])
        pid1 = running["current_prompt_id"]
        self.assertEqual(running["completed_steps"], 1)

        # Enqueue a second batch to ensure cancelling the first unblocks the global FIFO runner.
        queued_batch, _ = await self.runner.create_batch(
            _make_batch_body(sequence="seq_cancel_unrecognized_followup", timeline_doc=tl, steps=steps[:1])
        )
        self.assertEqual(queued_batch["state"], "queued")

        # Move pid1 into history with an unrecognized status (status=None).
        row1 = self.server.prompt_queue.start_prompt(pid1)
        with self.server.prompt_queue.mutex:
            self.server.prompt_queue.currently_running.pop(pid1, None)
            self.server.prompt_queue.history[pid1] = {"prompt": row1, "outputs": {}, "status": None}

        build_calls = []

        def fake_video_build(req_body, *, cancelled=None):
            build_calls.append(copy.deepcopy(req_body))
            return {"ok": True}

        with mock.patch("h3_continuity.timeline_node.request_video_build", side_effect=fake_video_build):
            deferred = await self.runner.cancel_batch(batch["id"])
            self.assertEqual(deferred["state"], "running")
            self.assertTrue(deferred["cancel_requested"])
            self.assertEqual(deferred["current_prompt_id"], pid1)

            self.assertTrue(await self.runner.tick())
            if self.runner._draft_tasks:
                await asyncio.gather(
                    *(t for entries in list(self.runner._draft_tasks.values()) for t, _ in list(entries))
                )

        final = studio_batches.get_batch(batch["id"], include_graph=True)
        self.assertEqual(final["state"], "cancelled")
        self.assertIsNone(final["current_prompt_id"])
        self.assertFalse(final["pause_requested"])
        self.assertFalse(final["cancel_requested"])
        self.assertEqual(final["pause_reason"], "")
        self.assertEqual(final["error"], {"code": "cancelled", "message": "Batch cancelled.", "step_index": 1})
        self.assertEqual(final["graph_json"], "{}")
        self.assertEqual(final["steps"][1]["state"], "cancelled")

        cancel_events = [
            data
            for event, data, _ in self.server.events
            if event == "h3c-batch-updated"
            and data.get("batch_id") == batch["id"]
            and data.get("state") == "cancelled"
        ]
        self.assertEqual(len(cancel_events), 1)
        self.assertFalse(cancel_events[0]["step_completed"])
        self.assertEqual(len(build_calls), 1)
        self.assertEqual(build_calls[0]["name"], seq)

        # Global FIFO runner is no longer starved and advances the queued follow-up batch.
        self.assertTrue(await self.runner.tick())
        advanced = studio_batches.get_batch(queued_batch["id"])
        self.assertEqual(advanced["state"], "running")
        self.assertIsNotNone(advanced["current_prompt_id"])


if __name__ == "__main__":
    unittest.main()
