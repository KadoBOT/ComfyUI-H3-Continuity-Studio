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


if __name__ == "__main__":
    unittest.main()
