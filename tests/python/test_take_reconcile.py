"""Backend tests for atomic take manifest reconciliation on timeline undo/redo."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import nodes, routes, store, takes, timeline as rules, timing
from .helpers import box, document

KNOWN = dict(width=64, height=64, context_frames=39, carry_audio=True, ref_image_size="match",
             audio_context_frames=0)


class TakeReconcileTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-take-reconcile-")
        self.seq = "seq_reconcile_test"
        self.folder = os.path.join(self.root, self.seq)
        os.makedirs(self.folder, exist_ok=True)
        self.line = document([box("a", 107, seed=42), box("b", 107, cut=True, seed=99)])
        self.parsed = rules.parse(json.dumps(self.line))
        self.manifest = store.empty_manifest(self.seq)
        self.t_a1 = "2026-12-05T10:00:00"
        self.t_b1 = "2026-12-05T10:01:00"
        for idx, (item, created) in enumerate(zip(self.line["boxes"], (self.t_a1, self.t_b1))):
            entry = self._make_entry(idx, item["id"], item["seed"], created)
            self.manifest["segments"].append(entry)
            self._write_entry(entry)
        store.write_manifest(self.folder, self.manifest)
        self._patch_root = mock.patch.object(nodes, "sequences_root", return_value=self.root)
        self._patch_root.start()

    def tearDown(self):
        self._patch_root.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_entry(self, index, box_id, seed, created, stem=None, imported=False, source_name=None):
        layout = rules.layout_key(self.parsed, index, KNOWN["context_frames"])
        settings = rules.box_settings(
            rules.is_fresh(self.parsed, index),
            rules.box_slots(self.parsed, index, KNOWN["context_frames"]).mode,
            KNOWN["width"], KNOWN["height"], KNOWN["context_frames"],
            KNOWN["carry_audio"], KNOWN["ref_image_size"],
            audio_context_frames=KNOWN["audio_context_frames"],
        )
        stem = stem or store.stem(index + 1)
        entry = {
            "index": index + 1,
            "stem": stem,
            "frames": 107,
            "context_frames": 0,
            "carried_audio": False,
            "latent_width": KNOWN["width"],
            "latent_height": KNOWN["height"],
            "video": {"file": f"{stem}.mp4", "width": KNOWN["width"], "height": KNOWN["height"], "frames": 107, "fps": 24.0},
            "audio_sample_rate": 24000,
            "created": created,
            "timeline": {
                "box": box_id,
                "layout": layout,
                "settings": settings,
                "seed": seed,
            },
        }
        if imported:
            entry["imported"] = True
            entry["has_latents"] = False
            entry["source_name"] = source_name or "clip.mp4"
            entry["timeline"]["imported"] = True
            entry["timeline"]["source_name"] = entry["source_name"]
        return entry

    def _write_entry(self, entry, payload=b"fake-mp4-data"):
        store.save_segment(
            self.folder, entry,
            torch.zeros(1, 24, timing.tokens_for_frames(entry["frames"]), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(entry["frames"])),
            None,
        )
        with open(os.path.join(self.folder, entry["video"]["file"]), "wb") as handle:
            handle.write(payload)

    def _body(self, **extra):
        return {"name": self.seq, "timeline": json.dumps(self.line), "settings": KNOWN, **extra}

    def test_undo_and_redo_after_clear_restores_and_vacates_take(self):
        cleared = takes.clear(self._body(box="a"))
        self.assertTrue(cleared["ok"], cleared)
        self.assertIn("a", store.load_manifest(self.folder).get("vacated", []))

        # Undo clear: reconcile brings back self.t_a1 and clears vacated.
        undone = takes.reconcile(self._body(active_takes={"a": self.t_a1}))
        self.assertTrue(undone["ok"], undone)
        self.assertTrue(undone["reconciled"])
        self.assertEqual(undone["missing"], [])
        self.assertEqual(undone["active_takes"]["a"], self.t_a1)
        manifest = store.load_manifest(self.folder)
        self.assertNotIn("vacated", manifest)
        self.assertEqual([seg["created"] for seg in manifest["segments"]], [self.t_a1, self.t_b1])

        # Redo clear: reconcile archives self.t_a1 again and marks a vacated.
        redone = takes.reconcile(self._body(active_takes={"a": None}))
        self.assertTrue(redone["ok"], redone)
        self.assertTrue(redone["reconciled"])
        self.assertIsNone(redone["active_takes"]["a"])
        manifest2 = store.load_manifest(self.folder)
        self.assertIn("a", manifest2.get("vacated", []))
        self.assertEqual([store.box_of(seg) for seg in manifest2["segments"]], ["b"])

    def test_undo_and_redo_same_seed_switch_and_relink(self):
        # Archive t_a1 and put a newer same-seed take t_a2 in place for box a.
        self.assertTrue(takes.clear(self._body(box="a"))["ok"])
        t_a2 = "2026-12-05T10:15:00"
        second = self._make_entry(0, "a", 42, t_a2, stem="seg_0001")
        self._write_entry(second, payload=b"take-2-mp4")
        manifest = store.load_manifest(self.folder)
        manifest["segments"].insert(0, second)
        store.write_manifest(self.folder, manifest)

        # Undo same-seed switch: even though box a is done, reconcile swaps t_a1 back.
        undone = takes.reconcile(self._body(active_takes={"a": self.t_a1}))
        self.assertTrue(undone["ok"], undone)
        self.assertEqual(undone["active_takes"]["a"], self.t_a1)
        with open(os.path.join(self.folder, "seg_0001.mp4"), "rb") as handle:
            self.assertEqual(handle.read(), b"fake-mp4-data")

        # Redo same-seed switch: reconcile swaps t_a2 back.
        redone = takes.reconcile(self._body(active_takes={"a": t_a2}))
        self.assertTrue(redone["ok"], redone)
        self.assertEqual(redone["active_takes"]["a"], t_a2)
        with open(os.path.join(self.folder, "seg_0001.mp4"), "rb") as handle:
            self.assertEqual(handle.read(), b"take-2-mp4")

    def test_reconcile_rejects_when_sequence_busy(self):
        self.assertTrue(takes.clear(self._body(box="a"))["ok"])
        with mock.patch.object(takes, "busy", return_value=True):
            res = takes.reconcile(self._body(active_takes={"a": self.t_a1}))
        self.assertEqual(res, {"ok": False, "busy": True, "error": takes.BUSY})
        self.assertIn("a", store.load_manifest(self.folder).get("vacated", []))

    def test_reconcile_reports_permanently_deleted_take_while_syncing_other_valid_takes(self):
        # Permanently delete box a's active take, and clear box b (archiving t_b1).
        deleted = takes.delete(self._body(scope="current", box="a", apply=True))
        self.assertTrue(deleted["ok"], deleted)
        self.assertTrue(takes.clear(self._body(box="b"))["ok"])

        # Reconcile wants both t_a1 (deleted!) and t_b1 (archived!).
        res = takes.reconcile(self._body(active_takes={"a": self.t_a1, "b": self.t_b1}))
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["missing"]), 1)
        self.assertEqual(res["missing"][0]["id"], "a")
        self.assertEqual(res["missing"][0]["created"], self.t_a1)
        self.assertEqual(res["active_takes"]["b"], self.t_b1)
        self.assertIsNone(res["active_takes"]["a"])

    def test_reconcile_rolls_back_file_moves_on_io_error(self):
        self.assertTrue(takes.clear(self._body(box="a"))["ok"])
        manifest_before = store.load_manifest(self.folder)
        with mock.patch.object(store, "write_manifest", side_effect=OSError("disk full")):
            res = takes.reconcile(self._body(active_takes={"a": self.t_a1}))
        self.assertFalse(res["ok"])
        self.assertIn("disk full", res["error"])
        # Manifest and archived files remain intact after rollback.
        self.assertEqual(store.load_manifest(self.folder), manifest_before)
        self.assertEqual(len(takes.saved_takes(self.folder)), 1)

    def test_reconcile_does_not_collide_takes_with_same_created_timestamp(self):
        # Give both clips takes created within the exact same second.
        same_ts = "2026-12-05T12:00:00"
        manifest = store.empty_manifest(self.seq)
        entry_a = self._make_entry(0, "a", 42, same_ts, stem="seg_0001")
        entry_b = self._make_entry(1, "b", 99, same_ts, stem="seg_0002")
        self._write_entry(entry_a, payload=b"clip-a-same-sec")
        self._write_entry(entry_b, payload=b"clip-b-same-sec")
        manifest["segments"] = [entry_a, entry_b]
        store.write_manifest(self.folder, manifest)

        # 1) Keeping clip a while leaving clip b untouched must not drop clip b.
        keep_a = takes.reconcile(self._body(active_takes={"a": same_ts}))
        self.assertTrue(keep_a["ok"], keep_a)
        self.assertFalse(keep_a["reconciled"])
        self.assertEqual(keep_a["active_takes"]["a"], same_ts)
        self.assertEqual(keep_a["active_takes"]["b"], same_ts)

        # 2) Keeping clip a while vacating clip b must still displace/archive clip b.
        vacate_b = takes.reconcile(self._body(active_takes={"a": same_ts, "b": None}))
        self.assertTrue(vacate_b["ok"], vacate_b)
        self.assertTrue(vacate_b["reconciled"])
        self.assertEqual(vacate_b["active_takes"]["a"], same_ts)
        self.assertIsNone(vacate_b["active_takes"]["b"])
        self.assertEqual(len(takes.saved_takes(self.folder)), 1)

        # 3) Archive clip a too so both clips have archived takes with identical `created`.
        self.assertTrue(takes.clear(self._body(box="a"))["ok"])
        self.assertEqual(len(takes.saved_takes(self.folder)), 2)

        # Restoring clip a must restore clip a's payload, not clip b's.
        restore_a = takes.reconcile(self._body(active_takes={"a": same_ts}))
        self.assertTrue(restore_a["ok"], restore_a)
        self.assertTrue(restore_a["reconciled"])
        self.assertEqual(restore_a["active_takes"]["a"], same_ts)
        self.assertIsNone(restore_a["active_takes"]["b"])
        with open(os.path.join(self.folder, "seg_0001.mp4"), "rb") as handle:
            self.assertEqual(handle.read(), b"clip-a-same-sec")

        # 4) Permanently delete clip a's take while clip b still has an archived take with `same_ts`.
        deleted_a = takes.delete(self._body(scope="current", box="a", apply=True))
        self.assertTrue(deleted_a["ok"], deleted_a)
        steal_archived = takes.reconcile(self._body(active_takes={"a": same_ts}))
        self.assertTrue(steal_archived["ok"], steal_archived)
        self.assertFalse(steal_archived["reconciled"])
        self.assertEqual(len(steal_archived["missing"]), 1)
        self.assertEqual(steal_archived["missing"][0]["id"], "a")
        self.assertIsNone(steal_archived["active_takes"]["a"])

        # 5) Restore clip b so clip b is active with `same_ts`, then ask for clip a with `same_ts`.
        # Clip a must NOT steal clip b's active take.
        restore_b = takes.reconcile(self._body(active_takes={"b": same_ts}))
        self.assertTrue(restore_b["ok"], restore_b)
        self.assertEqual(restore_b["active_takes"]["b"], same_ts)
        steal_active = takes.reconcile(self._body(active_takes={"a": same_ts}))
        self.assertTrue(steal_active["ok"], steal_active)
        self.assertFalse(steal_active["reconciled"])
        self.assertEqual(len(steal_active["missing"]), 1)
        self.assertEqual(steal_active["missing"][0]["id"], "a")
        self.assertIsNone(steal_active["active_takes"]["a"])
        self.assertEqual(steal_active["active_takes"]["b"], same_ts)

    def test_reconcile_vacating_nonexistent_folder_is_noop(self):
        missing_seq = "seq_never_created"
        missing_folder = os.path.join(self.root, missing_seq)
        self.assertFalse(os.path.exists(missing_folder))

        res = takes.reconcile(self._body(name=missing_seq, active_takes={"a": None}))
        self.assertTrue(res["ok"], res)
        self.assertFalse(res["reconciled"])
        self.assertEqual(res["vacated"], [])
        self.assertEqual(res["missing"], [])
        self.assertIsNone(res["active_takes"]["a"])
        self.assertFalse(os.path.exists(missing_folder))

        # Requesting both a missing take and a vacate on a non-existent folder still does not create it.
        res2 = takes.reconcile(self._body(name=missing_seq, active_takes={"a": self.t_a1, "b": None}))
        self.assertTrue(res2["ok"], res2)
        self.assertFalse(res2["reconciled"])
        self.assertEqual(res2["vacated"], [])
        self.assertEqual(len(res2["missing"]), 1)
        self.assertEqual(res2["missing"][0]["id"], "a")
        self.assertFalse(os.path.exists(missing_folder))

    def test_reconcile_restores_and_vacates_layer_takes_and_clears_all_cached_video_keys(self):
        layer_line = document(
            [
                box(
                    "a",
                    107,
                    seed=42,
                    layers=[{"id": "la", "prompt": "Alt angle", "seed": 77}],
                    switch={"fade": 0, "cuts": [{"at": 40, "to": "la"}]},
                ),
                box("b", 107, cut=True, seed=99),
            ],
            requires=["video-layers-1"],
        )
        layer_parsed = rules.parse(json.dumps(layer_line))
        t_l1 = "2026-12-05T11:00:00"
        layer_stem = "layer_la_0001"
        layer_entry = {
            "layer": "la",
            "stem": layer_stem,
            "frames": 107,
            "context_frames": 0,
            "carried_audio": False,
            "latent_width": KNOWN["width"],
            "latent_height": KNOWN["height"],
            "video": {"file": f"{layer_stem}.mp4", "width": KNOWN["width"], "height": KNOWN["height"], "frames": 107, "fps": 24.0},
            "audio_sample_rate": 24000,
            "created": t_l1,
            "timeline": {"layer": "la", "box": "a", "seed": 77},
        }
        self._write_entry(layer_entry, payload=b"layer-take-1")
        manifest = store.load_manifest(self.folder)
        manifest["layers"] = [layer_entry]
        # Seed all cached video keys that must be invalidated on reconcile.
        for cache_key in (
            "full_video",
            "draft_video",
            "preview_video",
            "partial_video",
            "delivery_video",
            "track_full",
            "track_draft",
            "track_preview",
            "track_partial",
            "track_delivery",
        ):
            manifest[cache_key] = {"file": f"{cache_key}.mp4", "sources": ["stale"]}
        store.write_manifest(self.folder, manifest)

        # active_takes_map reports active layer take.
        active_map = takes.active_takes_map(manifest, layer_parsed)
        self.assertEqual(active_map["layer:la"], t_l1)

        # Vacate layer:la via reconcile -> archives layer take, clears all video + track_* keys, reports None in active_takes.
        layer_body = {"name": self.seq, "timeline": json.dumps(layer_line), "settings": KNOWN}
        vacated = takes.reconcile({**layer_body, "active_takes": {"layer:la": None}})
        self.assertTrue(vacated["ok"], vacated)
        self.assertTrue(vacated["reconciled"])
        self.assertIsNone(vacated["active_takes"]["layer:la"])
        manifest_after_vacate = store.load_manifest(self.folder)
        self.assertEqual(manifest_after_vacate.get("layers"), [])
        for cache_key in (
            "full_video",
            "draft_video",
            "preview_video",
            "partial_video",
            "delivery_video",
            "track_full",
            "track_draft",
            "track_preview",
            "track_partial",
            "track_delivery",
        ):
            self.assertNotIn(cache_key, manifest_after_vacate)

        # Simulate an archived layer entry missing top-level `layer` field to verify normalization on restore.
        archived_takes = takes.saved_takes(self.folder)
        self.assertEqual(len(archived_takes), 1)
        archived_meta = os.path.join(self.folder, archived_takes[0]["folder"], "take.json")
        if os.path.isfile(archived_meta):
            with open(archived_meta, "r", encoding="utf-8") as handle:
                meta = json.load(handle)
            meta.pop("layer", None)
            with open(archived_meta, "w", encoding="utf-8") as handle:
                json.dump(meta, handle)

        # Restore layer:la via reconcile -> brings layer entry back with normalized `entry["layer"] == "la"`.
        restored = takes.reconcile({**layer_body, "active_takes": {"layer:la": t_l1}})
        self.assertTrue(restored["ok"], restored)
        self.assertTrue(restored["reconciled"])
        self.assertEqual(restored["active_takes"]["layer:la"], t_l1)
        manifest_after_restore = store.load_manifest(self.folder)
        self.assertEqual(len(manifest_after_restore.get("layers", [])), 1)
        self.assertEqual(manifest_after_restore["layers"][0].get("layer"), "la")
        with open(os.path.join(self.folder, f"{layer_stem}.mp4"), "rb") as handle:
            self.assertEqual(handle.read(), b"layer-take-1")

    def test_route_constant_and_handler_exist(self):
        self.assertEqual(routes.RECONCILE_TAKES_ROUTE, "/h3c/timeline/takes/reconcile")
        self.assertTrue(callable(routes.timeline_reconcile_takes))


if __name__ == "__main__":
    unittest.main()
