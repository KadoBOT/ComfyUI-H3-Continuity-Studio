import copy
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

if "COMFY_ROOT" not in os.environ:
    _portable_comfy = Path.home() / "ComfyUI" / "ComfyUI_windows_portable" / "ComfyUI"
    if (_portable_comfy / "main.py").is_file():
        os.environ["COMFY_ROOT"] = str(_portable_comfy)

enable_comfy_cpu()

from h3_continuity import project_store, store, studio_batches, studio_db, takes, timeline  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
