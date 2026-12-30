"""Tests for Timeline API Records read-only WAL transactions, partial indexes, and batched queries."""

import copy
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

from h3_continuity.timeline_api import service
from h3_continuity.timeline_api.contracts import APIError, digest
from h3_continuity.timeline_api.records import Records


def _make_project_inputs(index: int, name=None):
    seq = f"api_{uuid.uuid4().hex}"
    body = {
        "name": name or f"Project {index:03d}",
        "profile": "native-turbo4",
        "timeline": {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 107, "prompt": f"Clip {index} opening."},
                {"id": "b2", "frames": 107, "prompt": f"Clip {index} closing.", "cut": True},
            ],
        },
    }
    prepared = {
        "name": seq,
        "timeline": copy.deepcopy(body["timeline"]),
        "settings": {"width": 512, "height": 512, "context_frames": 39},
        "boxes": [
            {"frames": 107, "generated": 107, "carried": 0, "delivered_range": [0, 107], "generated_range": [0, 107]},
            {"frames": 107, "generated": 107, "carried": 0, "delivered_range": [107, 214], "generated_range": [0, 107]},
        ],
        "assets": [],
        "fingerprint": f"fp_{index}",
    }
    profile = {"name": "native-turbo4", "sha256": "a" * 64, "output_fps": 24}
    return body, prepared, profile


def _trace_sql(records: Records, fn):
    statements = []
    orig_connect = records._connect

    def traced_connect():
        db = orig_connect()
        db.set_trace_callback(statements.append)
        return db

    records._connect = traced_connect
    try:
        result = fn()
    finally:
        records._connect = orig_connect
    return result, statements


def _count_prefix(statements, prefix):
    upper = prefix.upper()
    return sum(1 for stmt in statements if stmt.strip().upper().startswith(upper))


class RecordsReadOnlyAndIndexTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-records-perf-")
        self.records = Records(self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_pragmas_user_version_and_read_transaction_query_only(self):
        db = self.records._connect()
        try:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        finally:
            db.close()

        with self.records.read_transaction() as rdb:
            self.assertEqual(rdb.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                rdb.execute(
                    "INSERT INTO request_keys(scope, key, request_sha256, response) VALUES ('s','k','h','{}')"
                )

    def test_list_projects_50_runs_single_select_and_matches_project_summaries(self):
        created = []
        for i in range(50):
            body, prepared, profile = _make_project_inputs(i)
            created.append(self.records.create_project(body, prepared, profile, key=f"create-{i}"))

        # Update project 0 to revision 2 with a new name to verify JOIN picks current revision
        body0, prepared0, _ = _make_project_inputs(0, name="Project 000 Revised")
        prepared0["name"] = created[0]["sequence"]
        self.records.update_project(created[0]["id"], body0, prepared0, expected_revision=1)

        # Lease project 1 with a job and project 2 with a mutation
        plan1 = {
            "project_id": created[1]["id"],
            "revision": 1,
            "profile_sha256": created[1]["profile_sha256"],
            "fingerprint": created[1]["prepared"]["fingerprint"],
            "plan_sha256": "p" * 64,
            "selection": {"kind": "all"},
            "units": [{"id": "box:b1", "action": "render"}],
        }
        job1 = self.records.accept_job(
            created[1]["id"],
            {"expected_revision": 1, "plan_sha256": "p" * 64, "selection": {"kind": "all"}},
            plan1,
            key="job-1",
        )
        self.records.reserve_mutation(created[2]["id"], expected_revision=1, intent={"owner_token": "tok"})

        # Build baseline expected summaries from get_project()
        expected_summaries = []
        for proj in created:
            full = self.records.get_project(proj["id"])
            expected_summaries.append(
                {k: full[k] for k in ("id", "revision", "name", "profile", "profile_sha256", "created", "active_job")}
            )

        # Trace list_projects(limit=50): 0 BEGIN IMMEDIATE, 1 SELECT
        page50, stmts50 = _trace_sql(self.records, lambda: self.records.list_projects(limit=50))
        self.assertEqual(_count_prefix(stmts50, "BEGIN IMMEDIATE"), 0, stmts50)
        self.assertEqual(_count_prefix(stmts50, "BEGIN DEFERRED"), 1, stmts50)
        self.assertEqual(_count_prefix(stmts50, "SELECT"), 1, stmts50)
        self.assertEqual(page50["api_version"], 1)
        self.assertIsNone(page50["next_cursor"])
        self.assertEqual(page50["projects"], expected_summaries)
        self.assertEqual(page50["projects"][0]["name"], "Project 000 Revised")
        self.assertEqual(page50["projects"][0]["revision"], 2)
        self.assertEqual(page50["projects"][1]["active_job"], job1["id"])
        self.assertIsNone(page50["projects"][2]["active_job"])

        # Trace paginated list_projects with cursor: 0 BEGIN IMMEDIATE, 2 SELECTs (cursor check + page)
        first_page, stmts_p1 = _trace_sql(self.records, lambda: self.records.list_projects(limit=25))
        self.assertEqual(_count_prefix(stmts_p1, "BEGIN IMMEDIATE"), 0)
        self.assertEqual(_count_prefix(stmts_p1, "SELECT"), 1)
        self.assertIsNotNone(first_page["next_cursor"])

        second_page, stmts_p2 = _trace_sql(
            self.records, lambda: self.records.list_projects(cursor=first_page["next_cursor"], limit=25)
        )
        self.assertEqual(_count_prefix(stmts_p2, "BEGIN IMMEDIATE"), 0)
        self.assertEqual(_count_prefix(stmts_p2, "SELECT"), 2)
        self.assertIsNone(second_page["next_cursor"])
        self.assertEqual(first_page["projects"] + second_page["projects"], expected_summaries)

    def test_all_read_only_methods_run_zero_begin_immediate(self):
        body, prepared, profile = _make_project_inputs(0)
        proj = self.records.create_project(body, prepared, profile, key="create-ro")
        plan = {
            "project_id": proj["id"],
            "revision": 1,
            "profile_sha256": proj["profile_sha256"],
            "fingerprint": proj["prepared"]["fingerprint"],
            "plan_sha256": "p" * 64,
            "selection": {"kind": "all"},
            "units": [{"id": "box:b1", "action": "render"}],
        }
        job = self.records.accept_job(
            proj["id"],
            {"expected_revision": 1, "plan_sha256": "p" * 64, "selection": {"kind": "all"}},
            plan,
            key="job-ro",
        )
        self.records.save_attempt(job["id"], "box:b1", {"state": "verified"})
        self.records.finish_job(job["id"], [])
        op = self.records.reserve_mutation(proj["id"], expected_revision=1, intent={"owner_token": "secret-tok"})
        art = {
            "id": "artifact_001",
            "project_id": proj["id"],
            "sha256": "1" * 64,
            "kind": "box",
            "blob": "artifacts/1.mp4",
        }
        self.records.put_immutable_blob_record("artifact", art)

        read_calls = [
            ("lookup_key", lambda: self.records.lookup_key("project_create", "create-ro", digest(body))),
            ("create_project_replay", lambda: self.records.create_project(body, prepared, profile, key="create-ro")),
            ("get_project", lambda: self.records.get_project(proj["id"])),
            ("list_projects", lambda: self.records.list_projects(limit=10)),
            ("get_job", lambda: self.records.get_job(job["id"])),
            ("latest_completed_job", lambda: self.records.latest_completed_job(proj["id"])),
            ("recoverable", lambda: self.records.recoverable()),
            ("owner_for_sequence", lambda: self.records.owner_for_sequence(proj["sequence"])),
            ("get_mutation", lambda: self.records.get_mutation(op["id"])),
            ("pending_mutations", lambda: self.records.pending_mutations()),
            ("get_blob_record", lambda: self.records.get_blob_record("artifact", "artifact_001")),
            ("get_blob_records", lambda: self.records.get_blob_records("artifact", ["artifact_001"])),
            ("find_artifact", lambda: self.records.find_artifact(proj["id"], "1" * 64)),
            ("find_artifacts", lambda: self.records.find_artifacts(proj["id"], ["1" * 64])),
        ]
        for label, fn in read_calls:
            with self.subTest(method=label):
                _, stmts = _trace_sql(self.records, fn)
                self.assertEqual(_count_prefix(stmts, "BEGIN IMMEDIATE"), 0, f"{label} ran BEGIN IMMEDIATE: {stmts}")
                self.assertGreaterEqual(_count_prefix(stmts, "BEGIN DEFERRED"), 1, f"{label} missing BEGIN DEFERRED: {stmts}")

        # Verify authorize_sequence() mutation path also runs 0 BEGIN IMMEDIATE
        with mock.patch.object(service, "_records_provider", lambda: self.records):
            _, stmts = _trace_sql(
                self.records,
                lambda: service.authorize_sequence(
                    proj["sequence"],
                    {"project_id": proj["id"], "operation_id": op["id"], "owner_token": "secret-tok"},
                    "take_use",
                ),
            )
        self.assertEqual(_count_prefix(stmts, "BEGIN IMMEDIATE"), 0, stmts)
        self.assertGreaterEqual(_count_prefix(stmts, "BEGIN DEFERRED"), 1, stmts)

        # Verify mutating calls still run BEGIN IMMEDIATE
        _, stmts_write = _trace_sql(
            self.records,
            lambda: self.records.put_blob_record("unit", {"id": proj["id"] + ":box:b1", "verified": True}),
        )
        self.assertEqual(_count_prefix(stmts_write, "BEGIN IMMEDIATE"), 1, stmts_write)

    def test_explain_query_plan_uses_partial_and_expression_indexes(self):
        body, prepared, profile = _make_project_inputs(0)
        proj = self.records.create_project(body, prepared, profile, key="create-idx")
        with self.records.transaction() as db:
            for i in range(200):
                state = "succeeded" if i % 2 == 0 else "failed"
                db.execute(
                    "INSERT INTO jobs(id, project_id, state, data) VALUES (?,?,?,?)",
                    (f"job-{i:04d}", proj["id"], state, json.dumps({"id": f"job-{i:04d}", "state": state})),
                )
            db.execute(
                "INSERT INTO jobs(id, project_id, state, data) VALUES (?,?,?,?)",
                ("job-active", proj["id"], "queued", json.dumps({"id": "job-active", "state": "queued"})),
            )
            db.execute(
                "INSERT INTO mutations(id, project_id, state, data) VALUES (?,?,?,?)",
                ("mut-1", proj["id"], "pending", json.dumps({"id": "mut-1"})),
            )
            db.execute(
                "INSERT INTO blobs(kind, id, data) VALUES ('artifact', ?, ?)",
                ("artifact_1", json.dumps({"id": "artifact_1", "project_id": proj["id"], "sha256": "b" * 64})),
            )

        with self.records.read_transaction() as db:
            def plan_text(sql, params=()):
                rows = db.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
                return " | ".join(row["detail"] for row in rows)

            rec_plan = plan_text("SELECT data FROM jobs WHERE state NOT IN ('succeeded','failed') ORDER BY ordinal,id")
            self.assertIn("idx_jobs_recoverable", rec_plan)
            self.assertNotIn("SCAN jobs\n", rec_plan)
            self.assertNotRegex(rec_plan, r"SCAN jobs(?! USING INDEX idx_jobs_recoverable)")

            lat_plan = plan_text(
                "SELECT data FROM jobs WHERE project_id=? AND state='succeeded' ORDER BY ordinal DESC LIMIT 1",
                (proj["id"],),
            )
            self.assertIn("idx_jobs_project_succeeded", lat_plan)
            self.assertNotIn("USE TEMP B-TREE", lat_plan)

            mut_plan = plan_text("SELECT data FROM mutations WHERE state='pending' ORDER BY id")
            self.assertIn("idx_mutations_pending", mut_plan)

            art_plan = plan_text(
                "SELECT data FROM blobs WHERE kind='artifact' AND json_extract(data,'$.project_id')=? "
                "AND json_extract(data,'$.sha256')=? ORDER BY id LIMIT 1",
                (proj["id"], "b" * 64),
            )
            self.assertIn("idx_blobs_artifact_project_sha", art_plan)

            batch_art_plan = plan_text(
                "SELECT id, json_extract(data,'$.sha256') AS sha256, data FROM blobs "
                "WHERE kind='artifact' AND json_extract(data,'$.project_id')=? "
                "AND json_extract(data,'$.sha256') IN (?,?)",
                (proj["id"], "b" * 64, "c" * 64),
            )
            self.assertIn("idx_blobs_artifact_project_sha", batch_art_plan)

    def test_concurrent_readers_do_not_block_or_raise_503_while_writer_holds_transaction(self):
        body, prepared, profile = _make_project_inputs(0)
        proj = self.records.create_project(body, prepared, profile, key="create-conc")

        writer_locked = threading.Event()
        release_writer = threading.Event()
        errors = []
        results = []

        def writer():
            try:
                with self.records.transaction() as db:
                    db.execute(
                        "INSERT INTO blobs(kind, id, data) VALUES ('note', 'w1', ?)",
                        (json.dumps({"id": "w1"}),),
                    )
                    writer_locked.set()
                    release_writer.wait(timeout=5.0)
            except BaseException as exc:
                errors.append(("writer", exc))
                writer_locked.set()

        def reader(idx):
            try:
                self.assertTrue(writer_locked.wait(timeout=5.0))
                listed = self.records.list_projects(limit=50)
                fetched = self.records.get_project(proj["id"])
                results.append((idx, len(listed["projects"]), fetched["id"]))
            except BaseException as exc:
                errors.append((f"reader-{idx}", exc))

        t_writer = threading.Thread(target=writer)
        readers = [threading.Thread(target=reader, args=(i,)) for i in range(6)]
        t_writer.start()
        for t in readers:
            t.start()
        for t in readers:
            t.join(timeout=5.0)
        release_writer.set()
        t_writer.join(timeout=5.0)

        self.assertEqual(errors, [], f"Unexpected concurrency errors: {errors}")
        self.assertEqual(len(results), 6)
        for _, count, pid in results:
            self.assertEqual(count, 1)
            self.assertEqual(pid, proj["id"])

    def test_batched_helpers_edge_cases_dedup_chunking_and_lowest_id_parity(self):
        body, prepared, profile = _make_project_inputs(0)
        proj = self.records.create_project(body, prepared, profile, key="create-batch")

        # Empty inputs execute zero queries
        res_empty_blobs, stmts_eb = _trace_sql(self.records, lambda: self.records.get_blob_records("unit", []))
        self.assertEqual(res_empty_blobs, {})
        self.assertEqual(stmts_eb, [])

        res_empty_arts, stmts_ea = _trace_sql(self.records, lambda: self.records.find_artifacts(proj["id"], []))
        self.assertEqual(res_empty_arts, {})
        self.assertEqual(stmts_ea, [])

        # Duplicate sha256 picks lowest id, matching find_artifact()
        sha_dup = "d" * 64
        self.records.put_immutable_blob_record(
            "artifact",
            {"id": "artifact_z_second", "project_id": proj["id"], "sha256": sha_dup, "blob": "b2"},
        )
        self.records.put_immutable_blob_record(
            "artifact",
            {"id": "artifact_a_first", "project_id": proj["id"], "sha256": sha_dup, "blob": "b1"},
        )
        single = self.records.find_artifact(proj["id"], sha_dup)
        batched = self.records.find_artifacts(proj["id"], [sha_dup, sha_dup, "0" * 64])
        self.assertEqual(single["id"], "artifact_a_first")
        self.assertEqual(batched, {sha_dup: single})

        # Chunking > 500 keys works in one read_transaction
        with self.records.transaction() as db:
            for i in range(520):
                db.execute(
                    "INSERT INTO blobs(kind, id, data) VALUES ('unit', ?, ?)",
                    (f"u-{i:04d}", json.dumps({"id": f"u-{i:04d}", "idx": i})),
                )
        keys = [f"u-{i:04d}" for i in range(520)] + ["u-missing"]
        fetched, stmts = _trace_sql(self.records, lambda: self.records.get_blob_records("unit", keys))
        self.assertEqual(_count_prefix(stmts, "BEGIN IMMEDIATE"), 0)
        self.assertEqual(_count_prefix(stmts, "BEGIN DEFERRED"), 1)
        self.assertEqual(len(fetched), 520)
        self.assertEqual(fetched["u-0519"]["idx"], 519)

    def test_put_immutable_blob_records_batching_conflicts_chunking_and_concurrency(self):
        # Empty input executes zero SQLite queries
        res_empty, stmts_empty = _trace_sql(self.records, lambda: self.records.put_immutable_blob_records("take", []))
        self.assertEqual(res_empty, [])
        self.assertEqual(stmts_empty, [])

        # Intra-batch duplicate ID with conflicting payload raises 409 without touching SQLite
        conflict_batch = [
            {"id": "take_dup", "seed": 1},
            {"id": "take_dup", "seed": 2},
        ]
        with self.assertRaises(APIError) as ctx:
            _trace_sql(self.records, lambda: self.records.put_immutable_blob_records("take", conflict_batch))
        self.assertEqual(ctx.exception.code, "immutable_conflict")
        self.assertEqual(ctx.exception.status, 409)

        # Cold batch insert (including identical duplicate) runs 1 BEGIN DEFERRED + 1 BEGIN IMMEDIATE
        batch = [{"id": f"take_{i:03d}", "seed": i} for i in range(5)]
        batch_with_dup = batch + [copy.deepcopy(batch[0])]
        returned, stmts_cold = _trace_sql(
            self.records, lambda: self.records.put_immutable_blob_records("take", batch_with_dup)
        )
        self.assertEqual(returned, batch_with_dup)
        self.assertEqual(_count_prefix(stmts_cold, "BEGIN DEFERRED"), 1, stmts_cold)
        self.assertEqual(_count_prefix(stmts_cold, "BEGIN IMMEDIATE"), 1, stmts_cold)

        # Warm batch re-check runs 1 BEGIN DEFERRED and 0 BEGIN IMMEDIATE
        returned_warm, stmts_warm = _trace_sql(
            self.records, lambda: self.records.put_immutable_blob_records("take", batch)
        )
        self.assertEqual(returned_warm, batch)
        self.assertEqual(_count_prefix(stmts_warm, "BEGIN DEFERRED"), 1, stmts_warm)
        self.assertEqual(_count_prefix(stmts_warm, "BEGIN IMMEDIATE"), 0, stmts_warm)

        # Conflict against existing row raises 409 during read_transaction with 0 writes
        mixed_conflict = [
            {"id": "take_000", "seed": 999},
            {"id": "take_new_should_not_persist", "seed": 42},
        ]
        stmts_conflict = []
        orig_connect = self.records._connect

        def traced_connect():
            db = orig_connect()
            db.set_trace_callback(stmts_conflict.append)
            return db

        self.records._connect = traced_connect
        try:
            with self.assertRaises(APIError) as ctx_existing:
                self.records.put_immutable_blob_records("take", mixed_conflict)
        finally:
            self.records._connect = orig_connect
        self.assertEqual(ctx_existing.exception.code, "immutable_conflict")
        self.assertEqual(ctx_existing.exception.status, 409)
        self.assertEqual(_count_prefix(stmts_conflict, "BEGIN IMMEDIATE"), 0, stmts_conflict)
        self.assertEqual(self.records.get_blob_records("take", ["take_new_should_not_persist"]), {})

        # Chunking > 500 records works in 1 write transaction cold and 0 write transactions warm
        large_batch = [{"id": f"take_bulk_{i:04d}", "seed": i} for i in range(520)]
        _, stmts_bulk_cold = _trace_sql(
            self.records, lambda: self.records.put_immutable_blob_records("take", large_batch)
        )
        self.assertEqual(_count_prefix(stmts_bulk_cold, "BEGIN IMMEDIATE"), 1, stmts_bulk_cold)
        _, stmts_bulk_warm = _trace_sql(
            self.records, lambda: self.records.put_immutable_blob_records("take", large_batch)
        )
        self.assertEqual(_count_prefix(stmts_bulk_warm, "BEGIN IMMEDIATE"), 0, stmts_bulk_warm)
        self.assertEqual(_count_prefix(stmts_bulk_warm, "BEGIN DEFERRED"), 1, stmts_bulk_warm)
        self.assertEqual(self.records.get_blob_record("take", "take_bulk_0519")["seed"], 519)

        # Concurrent cold batch calls succeed without sqlite3.IntegrityError
        concurrent_batch = [{"id": f"take_conc_{i:03d}", "seed": i} for i in range(40)]
        barrier = threading.Barrier(6)
        errors = []

        def worker():
            try:
                barrier.wait(timeout=5.0)
                self.records.put_immutable_blob_records("take", concurrent_batch)
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)
        self.assertEqual(errors, [], f"Unexpected concurrency errors: {errors}")
        self.assertEqual(len(self.records.get_blob_records("take", [r["id"] for r in concurrent_batch])), 40)

        # Concurrent race conflict: another writer inserts conflicting payload between read_transaction and transaction
        race_batch = [
            {"id": "take_race_1", "seed": 1},
            {"id": "take_race_2", "seed": 2},
        ]
        orig_tx = self.records.transaction

        def racing_tx():
            with orig_tx() as db:
                db.execute(
                    "INSERT INTO blobs VALUES (?,?,?)",
                    ("take", "take_race_1", json.dumps({"id": "take_race_1", "seed": 999})),
                )
            return orig_tx()

        with mock.patch.object(self.records, "transaction", side_effect=racing_tx):
            with self.assertRaises(APIError) as ctx_race:
                self.records.put_immutable_blob_records("take", race_batch)
        self.assertEqual(ctx_race.exception.code, "immutable_conflict")
        self.assertEqual(ctx_race.exception.status, 409)
        self.assertEqual(self.records.get_blob_records("take", ["take_race_2"]), {})


class BatchedCallSitesRegressionTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-batch-calls-")
        self.records = Records(self.root)
        self.output_root = Path(self.root) / "output"
        self.output_root.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_list_takes_batches_artifact_lookup_without_artifacts_get(self):
        body, prepared, profile = _make_project_inputs(0)
        proj = self.records.create_project(body, prepared, profile, key="create-takes")

        seq_folder = self.output_root / proj["sequence"]
        take_dirs = []
        shas = {}
        for folder_name, stem, video_name, content in [
            ("take_box_1", "seg_0001", "seg_0001.mp4", b"video-box-1"),
            ("take_box_2", "seg_0002", "seg_0002.mp4", b"video-box-2"),
            ("take_bridge_1", "br_0001", "br_0001.mp4", b"video-bridge-1"),
        ]:
            tdir = seq_folder / folder_name
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / (stem + ".safetensors")).write_bytes(b"latent-" + content)
            (tdir / (stem + "_last.png")).write_bytes(b"png-" + content)
            vpath = tdir / video_name
            vpath.write_bytes(content)
            import hashlib
            shas[folder_name] = hashlib.sha256(content).hexdigest()
            take_dirs.append((folder_name, stem, video_name))

        # Store artifacts for take_box_1 and take_bridge_1 (leave take_box_2 without artifact)
        art_box1 = {
            "id": "artifact_box_1",
            "project_id": proj["id"],
            "sha256": shas["take_box_1"],
            "kind": "box",
            "blob": "artifacts/box1.mp4",
            "download_url": "/h3c/api/v1/artifacts/artifact_box_1/download",
        }
        art_br1 = {
            "id": "artifact_bridge_1",
            "project_id": proj["id"],
            "sha256": shas["take_bridge_1"],
            "kind": "bridge",
            "blob": "artifacts/br1.mp4",
            "download_url": "/h3c/api/v1/artifacts/artifact_bridge_1/download",
        }
        self.records.put_immutable_blob_record("artifact", art_box1)
        self.records.put_immutable_blob_record("artifact", art_br1)

        fake_artifacts = mock.MagicMock()
        fake_artifacts.get.side_effect = AssertionError("list_takes must not call artifacts.get()")

        fake_assets = types.SimpleNamespace(roots={"output": self.output_root}, records=self.records)
        api = service.TimelineAPI(self.records, mock.MagicMock(), fake_assets, artifacts=fake_artifacts)

        saved_entries = [
            {"folder": fn, "entry": {"stem": stem, "video": {"file": vname}}}
            for fn, stem, vname in take_dirs
        ]
        listing = {
            "ok": True,
            "busy": False,
            "box": {
                "in_use": "take_box_1",
                "takes": [
                    {"folder": "take_box_1", "seed": 1, "created": "2026-01-01T00:00:00Z", "usable": True, "why": None, "bytes": 100},
                    {"folder": "take_box_2", "seed": 2, "created": "2026-01-02T00:00:00Z", "usable": True, "why": None, "bytes": 100},
                ],
                "warnings": [],
            },
            "bridge": {
                "in_use": "take_bridge_1",
                "takes": [
                    {"folder": "take_bridge_1", "seed": 3, "created": "2026-01-03T00:00:00Z", "usable": True, "why": None, "bytes": 100},
                ],
                "warnings": [],
            },
        }

        class FakeSeq:
            def __init__(self, *args, **kwargs):
                self.folder = seq_folder
                self.saved = saved_entries

        fake_nodes = types.SimpleNamespace(sequence_read_lock=lambda _f: mock.MagicMock(__enter__=lambda s: None, __exit__=lambda *a: False))
        fake_takes = types.SimpleNamespace(ERRORS=(ValueError,), _Sequence=FakeSeq, listing_for_sequence=lambda _s, _b: listing)
        fake_timeline_node = types.SimpleNamespace(read_request=lambda _b: (None, seq_folder, {}, {}))

        import h3_continuity

        with mock.patch.dict(
            sys.modules,
            {
                "h3_continuity.nodes": fake_nodes,
                "h3_continuity.takes": fake_takes,
                "h3_continuity.timeline_node": fake_timeline_node,
            },
        ), mock.patch.object(
            h3_continuity, "nodes", fake_nodes, create=True
        ), mock.patch.object(
            h3_continuity, "takes", fake_takes, create=True
        ), mock.patch.object(
            h3_continuity, "timeline_node", fake_timeline_node, create=True
        ), mock.patch.object(
            self.records, "find_artifacts", wraps=self.records.find_artifacts
        ) as spy_find_artifacts, mock.patch.object(
            self.records, "find_artifact", side_effect=AssertionError("list_takes must use batched find_artifacts()")
        ):
            res = api.list_takes(proj["id"], "b1")

        self.assertEqual(spy_find_artifacts.call_count, 1)
        self.assertEqual(fake_artifacts.get.call_count, 0)
        self.assertEqual(len(res["box"]["takes"]), 2)
        self.assertEqual(res["box"]["takes"][0]["video"], {k: v for k, v in art_box1.items() if k != "blob"})
        self.assertNotIn("blob", res["box"]["takes"][0]["video"])
        self.assertNotIn("video", res["box"]["takes"][1])
        self.assertEqual(len(res["bridge"]["takes"]), 1)
        self.assertEqual(res["bridge"]["takes"][0]["video"], {k: v for k, v in art_br1.items() if k != "blob"})

    def _build_list_takes_fixture(self, proj, n_box, n_bridge):
        import hashlib

        seq_folder = self.output_root / proj["sequence"]
        saved_entries = []
        box_takes = []
        bridge_takes = []
        for idx in range(n_box + n_bridge):
            is_box = idx < n_box
            prefix = "box" if is_box else "bridge"
            folder_name = f"take_{prefix}_{idx:04d}"
            stem = f"seg_{idx:04d}" if is_box else f"br_{idx:04d}"
            vname = f"{stem}.mp4"
            tdir = seq_folder / folder_name
            tdir.mkdir(parents=True, exist_ok=True)
            content = f"video-{prefix}-{idx:04d}".encode()
            (tdir / (stem + ".safetensors")).write_bytes(b"latent-" + content)
            (tdir / (stem + "_last.png")).write_bytes(b"png-" + content)
            (tdir / vname).write_bytes(content)
            sha = hashlib.sha256(content).hexdigest()
            if idx % 2 == 0:
                self.records.put_immutable_blob_record(
                    "artifact",
                    {
                        "id": f"artifact_{idx:04d}",
                        "project_id": proj["id"],
                        "sha256": sha,
                        "kind": prefix,
                        "blob": f"artifacts/{idx:04d}.mp4",
                        "download_url": f"/h3c/api/v1/artifacts/artifact_{idx:04d}/download",
                    },
                )
            saved_entries.append({"folder": folder_name, "entry": {"stem": stem, "video": {"file": vname}}})
            item = {
                "folder": folder_name,
                "seed": idx + 1,
                "created": f"2026-01-01T00:00:{idx % 60:02d}Z",
                "usable": True,
                "why": None,
                "bytes": len(content),
            }
            if is_box:
                box_takes.append(item)
            else:
                bridge_takes.append(item)

        listing = {
            "ok": True,
            "busy": False,
            "box": {"in_use": box_takes[0]["folder"] if box_takes else None, "takes": box_takes, "warnings": []},
            "bridge": (
                {"in_use": bridge_takes[0]["folder"], "takes": bridge_takes, "warnings": []}
                if bridge_takes
                else None
            ),
        }

        class FakeSeq:
            def __init__(self, *args, **kwargs):
                self.folder = seq_folder
                self.saved = saved_entries

        return seq_folder, listing, FakeSeq

    def test_list_takes_100_batches_immutable_records_releases_lock_and_matches_fallback(self):
        body, prepared, profile = _make_project_inputs(0)
        proj = self.records.create_project(body, prepared, profile, key="create-takes-100")
        seq_folder, listing, FakeSeq = self._build_list_takes_fixture(proj, n_box=60, n_bridge=40)

        lock_held = [False]
        lock_state_at_put = []
        lock_state_at_find = []

        class TrackingLock:
            def __enter__(self):
                lock_held[0] = True
                return self

            def __exit__(self, *args):
                lock_held[0] = False
                return False

        orig_batch_put = self.records.put_immutable_blob_records
        orig_find_artifacts = self.records.find_artifacts

        def tracked_batch_put(*args, **kwargs):
            lock_state_at_put.append(lock_held[0])
            return orig_batch_put(*args, **kwargs)

        def tracked_find_artifacts(*args, **kwargs):
            lock_state_at_find.append(lock_held[0])
            return orig_find_artifacts(*args, **kwargs)

        fake_nodes = types.SimpleNamespace(sequence_read_lock=lambda _f: TrackingLock())
        fake_takes = types.SimpleNamespace(
            ERRORS=(ValueError,), _Sequence=FakeSeq, listing_for_sequence=lambda _s, _b: listing
        )
        fake_timeline_node = types.SimpleNamespace(read_request=lambda _b: (None, seq_folder, {}, {}))
        fake_assets = types.SimpleNamespace(roots={"output": self.output_root}, records=self.records)
        fake_artifacts = mock.MagicMock()
        fake_artifacts.get.side_effect = lambda aid: {
            k: v for k, v in self.records.get_blob_record("artifact", aid).items() if k != "blob"
        }
        api = service.TimelineAPI(self.records, mock.MagicMock(), fake_assets, artifacts=fake_artifacts)

        import h3_continuity

        with mock.patch.dict(
            sys.modules,
            {
                "h3_continuity.nodes": fake_nodes,
                "h3_continuity.takes": fake_takes,
                "h3_continuity.timeline_node": fake_timeline_node,
            },
        ), mock.patch.object(
            h3_continuity, "nodes", fake_nodes, create=True
        ), mock.patch.object(
            h3_continuity, "takes", fake_takes, create=True
        ), mock.patch.object(
            h3_continuity, "timeline_node", fake_timeline_node, create=True
        ):
            with mock.patch.object(
                self.records, "put_immutable_blob_records", side_effect=tracked_batch_put
            ) as spy_put_batch, mock.patch.object(
                self.records,
                "put_immutable_blob_record",
                side_effect=AssertionError("list_takes must use batched put_immutable_blob_records()"),
            ), mock.patch.object(
                self.records, "find_artifacts", side_effect=tracked_find_artifacts
            ):
                cold_res, cold_stmts = _trace_sql(self.records, lambda: api.list_takes(proj["id"], "b1"))
                warm_res, warm_stmts = _trace_sql(self.records, lambda: api.list_takes(proj["id"], "b1"))

            self.assertEqual(spy_put_batch.call_count, 2)
            self.assertLessEqual(_count_prefix(cold_stmts, "BEGIN IMMEDIATE"), 1, cold_stmts)
            self.assertEqual(_count_prefix(cold_stmts, "BEGIN IMMEDIATE"), 1, cold_stmts)
            self.assertEqual(_count_prefix(warm_stmts, "BEGIN IMMEDIATE"), 0, warm_stmts)
            self.assertEqual(lock_state_at_put, [False, False])
            self.assertEqual(lock_state_at_find, [False, False])
            self.assertEqual(len(cold_res["box"]["takes"]), 60)
            self.assertEqual(len(cold_res["bridge"]["takes"]), 40)
            self.assertEqual(cold_res, warm_res)

            # Compare against minimal fallback records object lacking batched helpers
            minimal_records = types.SimpleNamespace(
                get_project=self.records.get_project,
                put_immutable_blob_record=self.records.put_immutable_blob_record,
                find_artifact=self.records.find_artifact,
            )
            fallback_api = service.TimelineAPI(
                minimal_records,
                mock.MagicMock(),
                types.SimpleNamespace(roots={"output": self.output_root}, records=minimal_records),
                artifacts=fake_artifacts,
            )
            fallback_res = fallback_api.list_takes(proj["id"], "b1")
            self.assertEqual(cold_res, fallback_res)

    def test_list_takes_concurrent_cold_calls_and_immutable_conflict_and_empty(self):
        # Empty takes list runs 0 BEGIN IMMEDIATE and skips put_immutable_blob_records
        body0, prepared0, profile0 = _make_project_inputs(1)
        proj_empty = self.records.create_project(body0, prepared0, profile0, key="create-takes-empty")
        seq_empty, listing_empty, FakeSeqEmpty = self._build_list_takes_fixture(proj_empty, n_box=0, n_bridge=0)
        fake_nodes = types.SimpleNamespace(
            sequence_read_lock=lambda _f: mock.MagicMock(__enter__=lambda s: None, __exit__=lambda *a: False)
        )
        api = service.TimelineAPI(
            self.records,
            mock.MagicMock(),
            types.SimpleNamespace(roots={"output": self.output_root}, records=self.records),
            artifacts=mock.MagicMock(),
        )
        import h3_continuity
        fake_takes_empty = types.SimpleNamespace(
            ERRORS=(ValueError,), _Sequence=FakeSeqEmpty, listing_for_sequence=lambda _s, _b: listing_empty
        )
        fake_tl_empty = types.SimpleNamespace(read_request=lambda _b: (None, seq_empty, {}, {}))
        with mock.patch.dict(
            sys.modules,
            {
                "h3_continuity.nodes": fake_nodes,
                "h3_continuity.takes": fake_takes_empty,
                "h3_continuity.timeline_node": fake_tl_empty,
            },
        ), mock.patch.object(
            h3_continuity, "nodes", fake_nodes, create=True
        ), mock.patch.object(
            h3_continuity, "takes", fake_takes_empty, create=True
        ), mock.patch.object(
            h3_continuity, "timeline_node", fake_tl_empty, create=True
        ), mock.patch.object(
            self.records,
            "put_immutable_blob_records",
            side_effect=AssertionError("empty list_takes must not call put_immutable_blob_records()"),
        ):
            empty_res, empty_stmts = _trace_sql(self.records, lambda: api.list_takes(proj_empty["id"], "b1"))
        self.assertEqual(_count_prefix(empty_stmts, "BEGIN IMMEDIATE"), 0, empty_stmts)
        self.assertEqual(empty_res["box"]["takes"], [])

        # Concurrent cold list_takes calls succeed without IntegrityError and return identical DTOs
        body, prepared, profile = _make_project_inputs(2)
        proj = self.records.create_project(body, prepared, profile, key="create-takes-conc")
        seq_folder, listing, FakeSeq = self._build_list_takes_fixture(proj, n_box=12, n_bridge=8)
        barrier = threading.Barrier(4)
        results = []
        errors = []

        fake_takes_conc = types.SimpleNamespace(
            ERRORS=(ValueError,), _Sequence=FakeSeq, listing_for_sequence=lambda _s, _b: listing
        )
        fake_tl_conc = types.SimpleNamespace(read_request=lambda _b: (None, seq_folder, {}, {}))
        with mock.patch.dict(
            sys.modules,
            {
                "h3_continuity.nodes": fake_nodes,
                "h3_continuity.takes": fake_takes_conc,
                "h3_continuity.timeline_node": fake_tl_conc,
            },
        ), mock.patch.object(
            h3_continuity, "nodes", fake_nodes, create=True
        ), mock.patch.object(
            h3_continuity, "takes", fake_takes_conc, create=True
        ), mock.patch.object(
            h3_continuity, "timeline_node", fake_tl_conc, create=True
        ):
            def run_list():
                try:
                    barrier.wait(timeout=5.0)
                    results.append(api.list_takes(proj["id"], "b1"))
                except BaseException as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=run_list) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10.0)

            self.assertEqual(errors, [], f"Unexpected concurrent list_takes errors: {errors}")
            self.assertEqual(len(results), 4)
            for res in results[1:]:
                self.assertEqual(res, results[0])

            # Mismatched stored take payload raises APIError("immutable_conflict", ..., status=409)
            first_take_id = results[0]["box"]["takes"][0]["id"]
            stored = self.records.get_blob_record("take", first_take_id)
            stored["seed"] = 999999
            self.records.put_blob_record("take", stored)
            with self.assertRaises(APIError) as ctx:
                api.list_takes(proj["id"], "b1")
            self.assertEqual(ctx.exception.code, "immutable_conflict")
            self.assertEqual(ctx.exception.status, 409)

    def test_planner_plan_batches_unit_record_reads_and_matches_per_unit_parity(self):
        # Stub ComfyUI-dependent modules only if ComfyUI is not installed in the test environment
        stubbed = {}
        if "folder_paths" not in sys.modules:
            stubbed["folder_paths"] = types.SimpleNamespace(
                get_output_directory=lambda: str(self.output_root),
                get_input_directory=lambda: str(self.output_root),
                get_temp_directory=lambda: str(self.output_root),
            )
        if "comfy_api" not in sys.modules:
            fake_video_types = types.SimpleNamespace(
                set_video_color_properties=lambda *a, **k: None,
                video_stream_color_space=lambda *a, **k: None,
            )
            fake_input_impl = types.SimpleNamespace(video_types=fake_video_types)
            fake_latest = types.SimpleNamespace(
                io=mock.MagicMock(),
                ui=mock.MagicMock(),
                _input_impl=fake_input_impl,
            )
            stubbed["comfy_api"] = types.SimpleNamespace(latest=fake_latest)
            stubbed["comfy_api.latest"] = fake_latest
            stubbed["comfy_api.latest._input_impl"] = fake_input_impl
            stubbed["comfy_api.latest._input_impl.video_types"] = fake_video_types
            stubbed["h3_continuity.nodes"] = types.SimpleNamespace(
                SEQUENCE_LOCK=threading.RLock(),
                sequences_root=lambda: str(self.output_root),
            )
            stubbed["h3_continuity.timeline_node"] = types.SimpleNamespace()
        with mock.patch.dict(sys.modules, stubbed):
            from h3_continuity.timeline_api import planning

            body, prepared, profile = _make_project_inputs(0)
            proj = self.records.create_project(body, prepared, profile, key="create-plan")

            profiles = types.SimpleNamespace(
                get=lambda *_a: profile,
                prepare=lambda *_a: {"fingerprint": proj["prepared"]["fingerprint"]},
            )
            native = {
                "ok": True,
                "boxes": [
                    {"id": "b1", "status": "done"},
                    {"id": "b2", "status": "done"},
                ],
                "bridges": [],
                "unit_evidence": {"box:b1": "ev1", "box:b2": "ev2"},
                "manifest_sha256": "m" * 64,
            }
            assets = types.SimpleNamespace(resolve=lambda *_a: [], records=self.records)
            planner = planning.Planner(profiles, assets, lambda _body: native)

            # Seed verified unit record for box:b1 only (box:b2 missing -> render)
            units = planner._units(proj)
            u1 = next(u for u in units if u["id"] == "box:b1")
            self.records.put_blob_record(
                "unit",
                {
                    "id": proj["id"] + ":box:b1",
                    "verified": True,
                    "input_sha256": u1["input_sha256"],
                    "native_sha256": "ev1",
                },
            )

            with mock.patch.object(
                self.records, "get_blob_records", wraps=self.records.get_blob_records
            ) as spy_batch, mock.patch.object(
                self.records, "get_blob_record", side_effect=AssertionError("Planner.plan must use batched get_blob_records()")
            ):
                batched_plan, stmts = _trace_sql(self.records, lambda: planner.plan(proj, {"kind": "all"}))

            self.assertEqual(spy_batch.call_count, 1)
            self.assertEqual(_count_prefix(stmts, "BEGIN IMMEDIATE"), 0, stmts)
            self.assertEqual(_count_prefix(stmts, "BEGIN DEFERRED"), 1, stmts)
            self.assertEqual(_count_prefix(stmts, "SELECT"), 1, stmts)

            # Compare against minimal fallback records object that only exposes get_blob_record
            minimal_records = types.SimpleNamespace(get_blob_record=self.records.get_blob_record)
            fallback_planner = planning.Planner(
                profiles,
                types.SimpleNamespace(resolve=lambda *_a: [], records=minimal_records),
                lambda _body: native,
            )
            fallback_plan = fallback_planner.plan(proj, {"kind": "all"})

            self.assertEqual(batched_plan, fallback_plan)
            actions = {u["id"]: u["action"] for u in batched_plan["units"]}
            self.assertEqual(actions, {"box:b1": "reuse", "box:b2": "render"})


class AssetsForPreIndexPerfTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="h3c-assets-for-perf-"))
        (self.root / "output" / "h3_previews").mkdir(parents=True, exist_ok=True)
        (self.root / "input").mkdir(parents=True, exist_ok=True)
        self.preview_path = self.root / "output" / "h3_previews" / "staged.png"
        self.preview_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 64)
        import hashlib
        self.preview_sha = hashlib.sha256(self.preview_path.read_bytes()).hexdigest()
        self.preview_file = {"type": "output", "subfolder": "h3_previews", "filename": "staged.png"}
        self.audio_path = self.root / "input" / "clip.wav"
        self.audio_path.write_bytes(b"RIFF" + b"0" * 60)
        self.audio_sha = hashlib.sha256(self.audio_path.read_bytes()).hexdigest()
        self.audio_file = {"type": "input", "subfolder": "", "filename": "clip.wav"}

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _stub_modules(self):
        stubbed = {}
        fake_folder_paths = types.SimpleNamespace(
            get_output_directory=lambda: str(self.root / "output"),
            get_input_directory=lambda: str(self.root / "input"),
            get_temp_directory=lambda: str(self.root / "temp"),
            get_directory_by_type=lambda kind: str(self.root / kind),
        )
        if "folder_paths" not in sys.modules:
            stubbed["folder_paths"] = fake_folder_paths
        if "comfy_api" not in sys.modules:
            fake_video_types = types.SimpleNamespace(
                set_video_color_properties=lambda *a, **k: None,
                video_stream_color_space=lambda *a, **k: None,
            )
            fake_input_impl = types.SimpleNamespace(video_types=fake_video_types)
            fake_latest = types.SimpleNamespace(
                io=mock.MagicMock(),
                ui=mock.MagicMock(),
                _input_impl=fake_input_impl,
            )
            stubbed["comfy_api"] = types.SimpleNamespace(latest=fake_latest)
            stubbed["comfy_api.latest"] = fake_latest
            stubbed["comfy_api.latest._input_impl"] = fake_input_impl
            stubbed["comfy_api.latest._input_impl.video_types"] = fake_video_types
            stubbed["h3_continuity.nodes"] = types.SimpleNamespace(
                SEQUENCE_LOCK=threading.RLock(),
                sequences_root=lambda: str(self.root / "output"),
            )
            stubbed["h3_continuity.timeline_node"] = types.SimpleNamespace()
        if "server" not in sys.modules:
            stubbed["server"] = types.SimpleNamespace(PromptServer=types.SimpleNamespace(instance=None))
        return stubbed, fake_folder_paths

    def _run_with_prepare(self, fn):
        import h3_continuity

        stubbed, fake_folder_paths = self._stub_modules()
        before_modules = set(sys.modules)
        before_pkg_attrs = set(h3_continuity.__dict__)
        try:
            with mock.patch.dict(sys.modules, stubbed):
                from h3_continuity import timeline_prepare
                with mock.patch.object(timeline_prepare, "folder_paths", fake_folder_paths):
                    return fn(timeline_prepare)
        finally:
            if stubbed:
                for mod_name in set(sys.modules) - before_modules:
                    if mod_name.startswith("h3_continuity."):
                        sys.modules.pop(mod_name, None)
                for attr in set(h3_continuity.__dict__) - before_pkg_attrs:
                    delattr(h3_continuity, attr)

    def _asset(self, bindings, *, audio=False):
        return {
            "file": dict(self.audio_file if audio else self.preview_file),
            "sha256": self.audio_sha if audio else self.preview_sha,
            "bindings": bindings,
        }

    def test_assets_for_pre_indexed_bindings_parity_and_duplicate_candidates(self):
        old_file = {"type": "output", "subfolder": "h3_previews", "filename": "old.png"}
        line = {
            "version": 1,
            "audio_clips": [{"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 2.0}],
            "voice_clips": [{"slot": "audio9"}],
            "plates": [{"id": "plate1", "slot": "image1"}],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 107,
                    "prompt": "Opening shot.",
                    "cut": True,
                    "previews": [
                        {"frame": 0, "target": {"kind": "first"}, "images": [{"request_id": "r1", "prompt_id": "p1", "batch_index": 0, "file": dict(old_file)}]},
                        {"frame": 50, "shot": 2, "images": []},
                        {"frame": 106, "target": {"kind": "last"}, "images": []},
                    ],
                }
            ],
            "still_requests": [
                {
                    "id": "r1",
                    "prompt_id": "p1",
                    "box": "b1",
                    "frame": 0,
                    "target": {"kind": "first"},
                    "images": [{"request_id": "r1", "prompt_id": "p1", "batch_index": 0, "file": dict(old_file)}],
                }
            ],
            "reference_preparation": {
                "version": 1,
                "assets": [
                    {
                        "key": "ref1",
                        "category": "cast",
                        "role": "identity",
                        "candidates": [
                            {
                                "id": "cand1",
                                "sha256": "a" * 64,
                                "input_fingerprint": "b" * 64,
                                "request_id": "r1",
                                "prompt_id": "p1",
                                "batch_index": 0,
                                "file": dict(old_file),
                            }
                        ],
                    }
                ],
                "requests": [
                    {
                        "id": "r1",
                        "images": [{"request_id": "r1", "prompt_id": "p1", "batch_index": 0, "file": dict(old_file)}],
                    }
                ],
            },
        }
        assets = [
            self._asset([{"kind": "audio_clip", "slot": "audio1"}, {"kind": "voice_clip", "slot": "audio9"}], audio=True),
            self._asset([
                {"kind": "plate", "id": "plate1"},
                {"kind": "guide", "box": "b1", "target": {"kind": "first"}},
                {"kind": "guide", "box": "b1", "shot": 2},
                {"kind": "guide", "box": "b1", "target": {"kind": "last"}},
                {"kind": "candidate", "request_id": "r1", "prompt_id": "p1", "batch_index": 0},
            ]),
        ]

        def run(tp):
            tp.assets_for(assets, line, {"api": {}}, {}, None, context=39)

            # Non-dict entries in image lists are safely ignored during candidate indexing
            noisy_line = {
                "version": 1,
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 107,
                        "previews": [
                            {"frame": 0, "target": {"kind": "first"}, "images": ["not-a-dict", None, {"request_id": "r2", "prompt_id": "p2", "batch_index": 0, "file": dict(old_file)}]},
                        ],
                    }
                ],
                "still_requests": [{"images": [42, {"request_id": "r2", "prompt_id": "p2", "batch_index": 0, "file": dict(old_file)}]}],
                "reference_preparation": {
                    "assets": [{"candidates": [["bad"], {"request_id": "r2", "prompt_id": "p2", "batch_index": 0, "file": dict(old_file)}]}],
                    "requests": [{"images": ["bad", {"request_id": "r2", "prompt_id": "p2", "batch_index": 0, "file": dict(old_file)}]}],
                },
            }
            tp.assets_for(
                [self._asset([{"kind": "candidate", "request_id": "r2", "prompt_id": "p2", "batch_index": 0}])],
                noisy_line,
                {"api": {}},
                {},
                None,
                context=39,
            )
            self.assertEqual(noisy_line["boxes"][0]["previews"][0]["images"][2]["file"], self.preview_file)
            self.assertEqual(noisy_line["still_requests"][0]["images"][1]["file"], self.preview_file)
            self.assertEqual(noisy_line["reference_preparation"]["assets"][0]["candidates"][1]["file"], self.preview_file)
            self.assertEqual(noisy_line["reference_preparation"]["requests"][0]["images"][1]["file"], self.preview_file)

        self._run_with_prepare(run)

        self.assertEqual(line["audio_clips"][0]["file"], self.audio_file)
        self.assertEqual(line["voice_clips"][0]["file"], self.audio_file)
        self.assertEqual(line["plates"][0]["image"], self.preview_file)
        for preview in line["boxes"][0]["previews"]:
            self.assertEqual(preview["guide"], self.preview_file)

        updated_candidates = [
            line["boxes"][0]["previews"][0]["images"][0]["file"],
            line["still_requests"][0]["images"][0]["file"],
            line["reference_preparation"]["assets"][0]["candidates"][0]["file"],
            line["reference_preparation"]["requests"][0]["images"][0]["file"],
        ]
        for entry in updated_candidates:
            self.assertEqual(entry, self.preview_file)
        # Every candidate assignment must be an independent copy
        self.assertEqual(len({id(entry) for entry in updated_candidates}), 4)

    def test_assets_for_error_messages_for_duplicates_non_lists_and_missing_candidates(self):
        cases = [
            (
                "duplicate_box_id",
                {"version": 1, "boxes": [{"id": "b1", "previews": []}, {"id": "b1", "previews": []}]},
                [self._asset([{"kind": "guide", "box": "b1", "target": {"kind": "first"}}])],
                "selector must identify one unique id: 'b1'",
            ),
            (
                "duplicate_plate_id",
                {"version": 1, "plates": [{"id": "p1"}, {"id": "p1"}]},
                [self._asset([{"kind": "plate", "id": "p1"}])],
                "selector must identify one unique id: 'p1'",
            ),
            (
                "duplicate_audio_slot",
                {"version": 1, "audio_clips": [{"slot": "audio1"}, {"slot": "audio1"}]},
                [self._asset([{"kind": "audio_clip", "slot": "audio1"}], audio=True)],
                "selector must identify one unique slot: 'audio1'",
            ),
            (
                "duplicate_voice_slot",
                {"version": 1, "voice_clips": [{"slot": "audio9"}, {"slot": "audio9"}]},
                [self._asset([{"kind": "voice_clip", "slot": "audio9"}], audio=True)],
                "selector must identify one unique slot: 'audio9'",
            ),
            (
                "non_list_boxes",
                {"version": 1, "boxes": "not-a-list"},
                [self._asset([{"kind": "guide", "box": "b1", "target": {"kind": "first"}}])],
                "selector collection must be a list",
            ),
            (
                "non_list_plates",
                {"version": 1, "plates": {"id": "p1"}},
                [self._asset([{"kind": "plate", "id": "p1"}])],
                "selector collection must be a list",
            ),
            (
                "non_list_audio_clips",
                {"version": 1, "audio_clips": None},
                [self._asset([{"kind": "audio_clip", "slot": "audio1"}], audio=True)],
                "selector collection must be a list",
            ),
            (
                "non_list_voice_clips",
                {"version": 1, "voice_clips": 42},
                [self._asset([{"kind": "voice_clip", "slot": "audio9"}], audio=True)],
                "selector collection must be a list",
            ),
            (
                "missing_candidate",
                {"version": 1, "boxes": [{"id": "b1", "frames": 107, "previews": []}]},
                [self._asset([{"kind": "candidate", "request_id": "missing", "prompt_id": "p1", "batch_index": 0}])],
                "candidate must identify saved preview or receipt metadata",
            ),
        ]

        def run(tp):
            for label, line, assets, expected_msg in cases:
                with self.subTest(case=label):
                    with self.assertRaises(tp.Invalid) as raised:
                        tp.assets_for(assets, copy.deepcopy(line), {"api": {}}, {}, None, context=39)
                    self.assertEqual(str(raised.exception), expected_msg)

        self._run_with_prepare(run)

    def test_assets_for_last_guide_collapses_to_first_on_single_frame_fresh_box(self):
        line = {
            "version": 1,
            "boxes": [
                {
                    "id": "b1",
                    "frames": 1,
                    "exact": True,
                    "prompt": "Single frame box.",
                    "cut": True,
                    "previews": [
                        {"frame": 0, "target": {"kind": "first"}, "images": []},
                        {"frame": 0, "target": {"kind": "last"}, "images": []},
                    ],
                }
            ],
        }

        def run(tp):
            # Binding both first and last on a 1-frame fresh box must collide because last collapses to first
            dup_assets = [
                self._asset([
                    {"kind": "guide", "box": "b1", "target": {"kind": "first"}},
                    {"kind": "guide", "box": "b1", "target": {"kind": "last"}},
                ])
            ]
            with self.assertRaises(tp.Invalid) as raised:
                tp.assets_for(dup_assets, copy.deepcopy(line), {"api": {}}, {}, None, context=39)
            self.assertEqual(str(raised.exception), "duplicate destination write")

            # Binding only last succeeds and updates the last preview target
            single_line = copy.deepcopy(line)
            single_assets = [self._asset([{"kind": "guide", "box": "b1", "target": {"kind": "last"}}])]
            tp.assets_for(single_assets, single_line, {"api": {}}, {}, None, context=39)
            self.assertEqual(single_line["boxes"][0]["previews"][1]["guide"], self.preview_file)

        self._run_with_prepare(run)

    def test_assets_for_120_boxes_parses_at_most_once_and_scales_linearly(self):
        import time

        def make_case(n, guide_kind="last"):
            old_file = {"type": "output", "subfolder": "h3_previews", "filename": "old.png"}
            boxes = []
            still_requests = []
            assets = []
            for i in range(n):
                bid = f"b{i + 1}"
                rid = f"req_{i + 1}"
                pid = f"prompt_{i + 1}"
                frame = 106 if guide_kind == "last" else 0
                boxes.append({
                    "id": bid,
                    "frames": 107,
                    "prompt": f"Clip {i + 1} prompt text.",
                    "cut": True,
                    "previews": [
                        {
                            "frame": frame,
                            "target": {"kind": guide_kind},
                            "images": [{"request_id": rid, "prompt_id": pid, "batch_index": 0, "file": dict(old_file)}],
                        }
                    ],
                })
                still_requests.append({
                    "id": rid,
                    "prompt_id": pid,
                    "box": bid,
                    "frame": frame,
                    "target": {"kind": guide_kind},
                    "images": [{"request_id": rid, "prompt_id": pid, "batch_index": 0, "file": dict(old_file)}],
                })
                assets.append(self._asset([
                    {"kind": "guide", "box": bid, "target": {"kind": guide_kind}},
                    {"kind": "candidate", "request_id": rid, "prompt_id": pid, "batch_index": 0},
                ]))
            return assets, {"version": 1, "boxes": boxes, "still_requests": still_requests}

        def run(tp):
            # Warm up lazy imports inside rules.parse so timing reflects steady-state assets_for
            warm_assets, warm_line = make_case(1, guide_kind="last")
            tp.assets_for(warm_assets, warm_line, {"api": {}}, {}, None, context=39)

            # 120 boxes with last-frame guides + candidate bindings: at most 1 rules.parse() call
            assets_120, line_120 = make_case(120, guide_kind="last")
            with mock.patch.object(tp.rules, "parse", wraps=tp.rules.parse) as spy_parse:
                t0 = time.perf_counter()
                tp.assets_for(assets_120, line_120, {"api": {}}, {}, None, context=39)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0

            self.assertEqual(spy_parse.call_count, 1)
            self.assertLess(elapsed_ms, 500.0, f"120-box assets_for took {elapsed_ms:.2f} ms (baseline 2220.45 ms)")
            for i in range(120):
                self.assertEqual(line_120["boxes"][i]["previews"][0]["guide"], self.preview_file)
                self.assertEqual(line_120["boxes"][i]["previews"][0]["images"][0]["file"], self.preview_file)
                self.assertEqual(line_120["still_requests"][i]["images"][0]["file"], self.preview_file)

            # Without any last-frame guide bindings, rules.parse() is not called at all
            assets_first, line_first = make_case(20, guide_kind="first")
            with mock.patch.object(tp.rules, "parse", wraps=tp.rules.parse) as spy_parse_first:
                tp.assets_for(assets_first, line_first, {"api": {}}, {}, None, context=39)
            self.assertEqual(spy_parse_first.call_count, 0)

        self._run_with_prepare(run)


class AssetsResolveBatchPerfTest(unittest.TestCase):
    def setUp(self):
        from h3_continuity.timeline_api import assets as assets_mod

        self.assets_mod = assets_mod
        self.root = Path(tempfile.mkdtemp(prefix="h3c-assets-resolve-perf-"))
        self.rec_root = self.root / "records"
        self.inp_root = self.root / "input"
        self.out_root = self.root / "output"
        self.usr_root = self.root / "user"
        for directory in (self.rec_root, self.inp_root, self.out_root, self.usr_root):
            directory.mkdir(parents=True, exist_ok=True)
        self.records = Records(self.rec_root)
        self.assets = assets_mod.Assets(
            self.records,
            {"input": self.inp_root, "output": self.out_root, "user": self.usr_root},
        )
        with assets_mod._FILE_HASH_LOCK:
            assets_mod._FILE_HASH_CACHE.clear()

    def tearDown(self):
        with self.assets_mod._FILE_HASH_LOCK:
            self.assets_mod._FILE_HASH_CACHE.clear()
        shutil.rmtree(self.root, ignore_errors=True)

    def _register_audio_asset(self, index: int):
        import hashlib

        payload = f"batched-audio-asset-{index:04d}".encode("utf-8") * 16
        sha = hashlib.sha256(payload).hexdigest()
        orig = self.rec_root / "originals" / f"{sha}.wav"
        orig.parent.mkdir(parents=True, exist_ok=True)
        orig.write_bytes(payload)
        native = self.inp_root / "h3_api" / "audio" / f"{sha}.wav"
        native.parent.mkdir(parents=True, exist_ok=True)
        native.write_bytes(payload)
        asset_id = "asset_" + sha
        record = {
            "version": 1,
            "id": asset_id,
            "sha256": sha,
            "size": len(payload),
            "kinds": ["audio"],
            "media": {"format": "wav"},
            "blob": f"originals/{sha}.wav",
            "files": {"audio": {"type": "input", "subfolder": "h3_api/audio", "filename": f"{sha}.wav"}},
        }
        self.records.put_blob_record("asset", record)
        return asset_id, sha, orig, native

    def test_resolve_50_assets_opens_single_connection_and_runs_one_select(self):
        bindings = []
        expected = []
        for idx in range(50):
            asset_id, sha, _orig, _native = self._register_audio_asset(idx)
            binding = {"kind": "audio_clip", "slot": f"audio{idx + 1}"}
            bindings.append({"asset_id": asset_id, "bindings": [binding]})
            expected.append(
                {
                    "file": {"type": "input", "subfolder": "h3_api/audio", "filename": f"{sha}.wav"},
                    "sha256": sha,
                    "bindings": [binding],
                }
            )

        connect_count = 0
        orig_connect = self.records._connect

        def counting_connect():
            nonlocal connect_count
            connect_count += 1
            return orig_connect()

        with mock.patch.object(self.records, "_connect", side_effect=counting_connect), mock.patch.object(
            self.records, "get_blob_records", wraps=self.records.get_blob_records
        ) as spy_batch, mock.patch.object(
            self.records,
            "get_blob_record",
            side_effect=AssertionError("Assets.resolve must use batched get_blob_records()"),
        ):
            resolved, stmts = _trace_sql(self.records, lambda: self.assets.resolve(bindings, {}, {}))

        self.assertEqual(connect_count, 1, f"Expected 1 SQLite connection, got {connect_count}")
        self.assertEqual(spy_batch.call_count, 1)
        self.assertEqual(_count_prefix(stmts, "BEGIN IMMEDIATE"), 0, stmts)
        self.assertEqual(_count_prefix(stmts, "BEGIN DEFERRED"), 1, stmts)
        self.assertEqual(_count_prefix(stmts, "SELECT"), 1, stmts)
        self.assertEqual(resolved, expected)

    def test_resolve_empty_and_duplicate_bindings_and_path_parity(self):
        # Empty bindings open zero SQLite connections
        empty_res, empty_stmts = _trace_sql(self.records, lambda: self.assets.resolve([], {}, {}))
        self.assertEqual(empty_res, [])
        self.assertEqual(empty_stmts, [])

        # Duplicate asset_id entries across bindings are deduplicated in SQL and grouped in input order
        asset_id_0, sha_0, orig_0, _native_0 = self._register_audio_asset(0)
        asset_id_1, sha_1, _orig_1, _native_1 = self._register_audio_asset(1)
        bindings = [
            {"asset_id": asset_id_0, "bindings": [{"kind": "audio_clip", "slot": "audio1"}]},
            {"asset_id": asset_id_1, "bindings": [{"kind": "audio_clip", "slot": "audio2"}]},
            {"asset_id": asset_id_0, "bindings": [{"kind": "voice_clip", "slot": "audio9"}]},
        ]
        resolved, stmts = _trace_sql(self.records, lambda: self.assets.resolve(bindings, {}, {}))
        self.assertEqual(_count_prefix(stmts, "BEGIN DEFERRED"), 1, stmts)
        self.assertEqual(_count_prefix(stmts, "SELECT"), 1, stmts)
        self.assertEqual(
            resolved,
            [
                {
                    "file": {"type": "input", "subfolder": "h3_api/audio", "filename": f"{sha_0}.wav"},
                    "sha256": sha_0,
                    "bindings": [
                        {"kind": "audio_clip", "slot": "audio1"},
                        {"kind": "voice_clip", "slot": "audio9"},
                    ],
                },
                {
                    "file": {"type": "input", "subfolder": "h3_api/audio", "filename": f"{sha_1}.wav"},
                    "sha256": sha_1,
                    "bindings": [{"kind": "audio_clip", "slot": "audio2"}],
                },
            ],
        )

        # Single-asset Assets.path still fetches and validates original bytes cleanly
        self.assertEqual(self.assets.path(asset_id_0), orig_0.resolve())

    def test_resolve_error_responses_unchanged_for_not_found_changed_and_missing(self):
        asset_id_ok, _sha_ok, orig_ok, _native_ok = self._register_audio_asset(10)
        asset_id_changed, _sha_ch, orig_ch, native_ch = self._register_audio_asset(11)
        asset_id_missing, _sha_ms, orig_ms, native_ms = self._register_audio_asset(12)

        # 404 not_found when an asset_id does not exist
        with self.assertRaises(APIError) as ctx_404:
            self.assets.resolve(
                [
                    {"asset_id": asset_id_ok, "bindings": [{"kind": "audio_clip", "slot": "audio1"}]},
                    {"asset_id": "asset_" + ("0" * 64), "bindings": [{"kind": "audio_clip", "slot": "audio2"}]},
                ],
                {},
                {},
            )
        self.assertEqual(ctx_404.exception.code, "not_found")
        self.assertEqual(ctx_404.exception.status, 404)
        self.assertEqual(str(ctx_404.exception), "Asset or artifact was not found.")

        # 422 asset_changed when original bytes have been tampered with (and takes precedence over later missing asset)
        orig_ch.write_bytes(b"tampered-original-bytes")
        st = os.stat(orig_ch)
        os.utime(orig_ch, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        with self.assertRaises(APIError) as ctx_orig_changed:
            self.assets.resolve(
                [
                    {"asset_id": asset_id_changed, "bindings": [{"kind": "audio_clip", "slot": "audio1"}]},
                    {"asset_id": "asset_" + ("f" * 64), "bindings": [{"kind": "audio_clip", "slot": "audio2"}]},
                ],
                {},
                {},
            )
        self.assertEqual(ctx_orig_changed.exception.code, "asset_changed")
        self.assertEqual(ctx_orig_changed.exception.status, 422)

        # 422 asset_changed when native role bytes have been tampered with
        native_ms.write_bytes(b"tampered-native-bytes")
        st_nat = os.stat(native_ms)
        os.utime(native_ms, ns=(st_nat.st_atime_ns, st_nat.st_mtime_ns + 1_000_000))
        with self.assertRaises(APIError) as ctx_nat_changed:
            self.assets.resolve(
                [{"asset_id": asset_id_missing, "bindings": [{"kind": "audio_clip", "slot": "audio1"}]}],
                {},
                {},
            )
        self.assertEqual(ctx_nat_changed.exception.code, "asset_changed")
        self.assertEqual(ctx_nat_changed.exception.status, 422)

        # 422 asset_missing when original file is deleted
        orig_ok.unlink()
        with self.assertRaises(APIError) as ctx_orig_missing:
            self.assets.resolve(
                [{"asset_id": asset_id_ok, "bindings": [{"kind": "audio_clip", "slot": "audio1"}]}],
                {},
                {},
            )
        self.assertEqual(ctx_orig_missing.exception.code, "asset_missing")
        self.assertEqual(ctx_orig_missing.exception.status, 422)

        # 422 asset_missing when native role file is deleted
        asset_id_nat_missing, _sha_nm, _orig_nm, native_nm = self._register_audio_asset(13)
        native_nm.unlink()
        with self.assertRaises(APIError) as ctx_nat_missing:
            self.assets.resolve(
                [{"asset_id": asset_id_nat_missing, "bindings": [{"kind": "audio_clip", "slot": "audio1"}]}],
                {},
                {},
            )
        self.assertEqual(ctx_nat_missing.exception.code, "asset_missing")
        self.assertEqual(ctx_nat_missing.exception.status, 422)


if __name__ == "__main__":
    unittest.main()
