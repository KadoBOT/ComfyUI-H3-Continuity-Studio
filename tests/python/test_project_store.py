"""Tests for h3_continuity.project_store, lightweight checkpoints, take protection, timeline project_id, and /h3c/projects routes."""

import asyncio
import copy
import datetime
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import torch
from safetensors.torch import save_file

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import nodes, project_store, routes, store, takes, timeline_node  # noqa: E402
from tests.python.helpers import box, document  # noqa: E402


KNOWN = dict(width=64, height=64, context_frames=39, carry_audio=True, ref_image_size="match", audio_context_frames=0)


def _write_take_files(directory, entry, payload=b"mp4-bytes"):
    os.makedirs(directory, exist_ok=True)
    stem = entry["stem"]
    tensors = {"video": torch.zeros((1, 4, 2, 2, 2)), "audio": torch.zeros((1, 2, 2))}
    save_file(tensors, os.path.join(directory, stem + ".safetensors"), metadata={"h3c": json.dumps(entry)})
    if entry.get("video"):
        with open(os.path.join(directory, entry["video"]["file"]), "wb") as handle:
            handle.write(payload)


def _seg_entry(index, box_id, created, seed=1, stem=None):
    stem = stem or store.stem(index)
    return {
        "index": index,
        "stem": stem,
        "frames": 22,
        "context_frames": 0,
        "created": created,
        "video": {"file": f"{stem}.mp4"},
        "timeline": {"box": box_id, "seed": seed},
    }


def _bridge_entry(box_id, created, seed=11):
    stem = f"bridge@{box_id}"
    return {
        "box": box_id,
        "stem": stem,
        "frames": 22,
        "created": created,
        "video": {"file": f"{stem}.mp4"},
        "timeline": {"bridge": box_id, "seed": seed},
    }


def _layer_entry(box_id, layer_id, created, seed=21):
    stem = f"layer@{layer_id}"
    return {
        "layer": layer_id,
        "stem": stem,
        "frames": 22,
        "created": created,
        "video": {"file": f"{stem}.mp4"},
        "timeline": {"box": box_id, "layer": layer_id, "seed": seed},
    }


class ProjectStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-project-store-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.output_dir = self.root / "output"
        self.sequences_dir = self.output_dir / "h3_sequences"
        self.user_dir = self.root / "user"
        self.system_dir = self.user_dir / "__system"
        self.sequences_dir.mkdir(parents=True, exist_ok=True)
        self.system_dir.mkdir(parents=True, exist_ok=True)

        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.system_dir / name),
        ).start()
        mock.patch.object(folder_paths, "get_user_directory", return_value=str(self.user_dir)).start()
        mock.patch.object(folder_paths, "get_output_directory", return_value=str(self.output_dir)).start()
        mock.patch.object(nodes, "sequences_root", return_value=str(self.sequences_dir)).start()
        mock.patch("h3_continuity.takes.busy", return_value=False).start()
        mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None).start()

    def _seq_folder(self, name="seq_a"):
        folder = str(self.sequences_dir / name)
        os.makedirs(folder, exist_ok=True)
        return folder

    def test_autosave_overwrites_single_current_json_without_growth(self):
        tl = document([box("a", 22, prompt="First beat")])
        for expected_rev in range(1, 11):
            tl["boxes"][0]["prompt"] = f"Beat revision {expected_rev}"
            res = project_store.save_current(
                "proj-alpha",
                title="Alpha Film",
                sequence="seq_alpha",
                timeline=tl,
                story_settings={"premise": "A quiet street"},
            )
            self.assertEqual(res["id"], "proj-alpha")
            self.assertEqual(res["revision"], expected_rev)
            self.assertNotIn("conflict", res)

        proj_dir = Path(project_store.projects_root()) / "proj-alpha"
        files = [p.name for p in proj_dir.iterdir() if p.is_file()]
        self.assertEqual(files, ["current.json"])

        loaded = project_store.load_current("proj-alpha")
        self.assertEqual(loaded["revision"], 10)
        self.assertEqual(loaded["timeline"]["boxes"][0]["prompt"], "Beat revision 10")
        self.assertEqual(loaded["story_settings"], {"premise": "A quiet street"})

        # Stale expected_revision returns conflict without overwriting.
        conflict = project_store.save_current(
            "proj-alpha",
            title="Stale",
            sequence="seq_alpha",
            timeline=tl,
            expected_revision=5,
        )
        self.assertTrue(conflict.get("conflict"))
        self.assertEqual(conflict["revision"], 10)
        self.assertEqual(project_store.load_current("proj-alpha")["title"], "Alpha Film")

        # Workflow snapshot is written only on explicit save_workflow_snapshot.
        snap_res = project_store.save_workflow_snapshot("proj-alpha", {"id": "g1", "nodes": []}, {"1": {}})
        self.assertTrue(snap_res["ok"])
        self.assertTrue((proj_dir / "workflow_snapshot.json").is_file())

    def test_checkpoint_save_zero_moves_and_repeatable_shared_restore(self):
        folder = self._seq_folder("seq_cp")
        t1 = _seg_entry(1, "a", "2026-11-29T08:00:01", seed=101)
        t2 = _seg_entry(2, "b", "2026-11-29T08:00:02", seed=202)
        b1 = _bridge_entry("b", "2026-11-29T08:00:03", seed=303)
        l1 = _layer_entry("a", "layer_a2", "2026-11-29T08:00:04", seed=404)
        _write_take_files(folder, t1, b"video-t1")
        _write_take_files(folder, t2, b"video-t2")
        _write_take_files(folder, b1, b"video-b1")
        _write_take_files(folder, l1, b"video-l1")
        manifest = {"version": 1, "name": "seq_cp", "segments": [t1, t2], "bridges": [b1], "layers": [l1], "takes": []}
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, prompt="A1", seed=101), box("b", 22, prompt="B1", seed=202)])
        project_store.save_current("proj-cp", title="Checkpoint Film", sequence="seq_cp", timeline=tl1)

        seg1_path = os.path.join(folder, "seg_0001.mp4")
        seg2_path = os.path.join(folder, "seg_0002.mp4")
        before_stat_1 = os.stat(seg1_path)
        before_stat_2 = os.stat(seg2_path)
        before_bytes = sum(p.stat().st_size for p in Path(folder).rglob("*") if p.is_file())

        # Save C1: ZERO file moves, active files untouched, zero extra bytes in sequence folder.
        c1 = project_store.save_checkpoint("proj-cp", "Cut 1", timeline=tl1, sequence="seq_cp")
        self.assertEqual(c1["active_takes"]["a"], "2026-11-29T08:00:01")
        self.assertEqual(c1["active_takes"]["b"], "2026-11-29T08:00:02")
        self.assertEqual(c1["active_takes"]["bridge:b"], "2026-11-29T08:00:03")
        self.assertEqual(c1["active_takes"]["layer:layer_a2"], "2026-11-29T08:00:04")

        after_stat_1 = os.stat(seg1_path)
        after_stat_2 = os.stat(seg2_path)
        after_bytes = sum(p.stat().st_size for p in Path(folder).rglob("*") if p.is_file())
        self.assertEqual((before_stat_1.st_ino, before_stat_1.st_size), (after_stat_1.st_ino, after_stat_1.st_size))
        self.assertEqual((before_stat_2.st_ino, before_stat_2.st_size), (after_stat_2.st_ino, after_stat_2.st_size))
        self.assertEqual(before_bytes, after_bytes)
        self.assertFalse(os.path.exists(os.path.join(folder, "takes")))

        # Replace seg_0002 with T3 (archiving T2 into takes/), save C2 (shares T1 with C1 and references T3).
        now = datetime.datetime(2026, 11, 29, 8, 5, 0)
        rel_t2 = store.move_take(folder, "seg_0002", now)
        t3 = _seg_entry(2, "b", "2026-11-29T08:05:00", seed=203)
        _write_take_files(folder, t3, b"video-t3")
        manifest["segments"] = [t1, t3]
        manifest["takes"] = [{"index": 2, "archived": now.isoformat(timespec="seconds"), "folder": rel_t2}]
        store.write_manifest(folder, manifest)

        tl2 = document([box("a", 22, prompt="A1", seed=101), box("b", 22, prompt="B2", seed=203)])
        project_store.save_current("proj-cp", title="Checkpoint Film", sequence="seq_cp", timeline=tl2)
        c2 = project_store.save_checkpoint("proj-cp", "Cut 2", timeline=tl2, sequence="seq_cp")
        self.assertEqual(c2["active_takes"]["a"], "2026-11-29T08:00:01")
        self.assertEqual(c2["active_takes"]["b"], "2026-11-29T08:05:00")

        # Restore C1 -> creates "Before restore", leaves T1 untouched, restores T2 (archiving T3).
        t1_stat_pre = os.stat(seg1_path)
        r1 = project_store.restore_checkpoint("proj-cp", c1["id"])
        self.assertEqual(r1["safety_checkpoint"]["name"], "Before restore")
        self.assertEqual(r1["project"]["timeline"]["boxes"][1]["prompt"], "B1")
        self.assertEqual(os.stat(seg1_path).st_ino, t1_stat_pre.st_ino)
        self.assertEqual(Path(seg2_path).read_bytes(), b"video-t2")
        self.assertEqual(
            next(e for e in store.load_manifest(folder)["segments"] if store.box_of(e) == "b")["created"],
            "2026-11-29T08:00:02",
        )

        # Restore C2 -> restores T3 while keeping shared T1 intact.
        r2 = project_store.restore_checkpoint("proj-cp", c2["id"])
        self.assertEqual(r2["project"]["timeline"]["boxes"][1]["prompt"], "B2")
        self.assertEqual(os.stat(seg1_path).st_ino, t1_stat_pre.st_ino)
        self.assertEqual(Path(seg2_path).read_bytes(), b"video-t3")

        # Restore C1 a SECOND time -> still succeeds identically!
        r3 = project_store.restore_checkpoint("proj-cp", c1["id"])
        self.assertEqual(r3["project"]["timeline"]["boxes"][1]["prompt"], "B1")
        self.assertEqual(os.stat(seg1_path).st_ino, t1_stat_pre.st_ino)
        self.assertEqual(Path(seg2_path).read_bytes(), b"video-t2")

        # Delete checkpoint works cleanly.
        del_res = project_store.delete_checkpoint("proj-cp", c2["id"])
        self.assertTrue(del_res["ok"])
        remaining_ids = {cp["id"] for cp in project_store.list_checkpoints("proj-cp")}
        self.assertNotIn(c2["id"], remaining_ids)

    def test_checkpoint_restore_rolls_back_on_missing_take(self):
        folder = self._seq_folder("seq_rb")
        t1 = _seg_entry(1, "a", "2026-11-29T09:00:01", seed=1)
        t2 = _seg_entry(2, "b", "2026-11-29T09:00:02", seed=2)
        _write_take_files(folder, t1, b"active-t1")
        _write_take_files(folder, t2, b"orig-t2")
        manifest = {"version": 1, "name": "seq_rb", "segments": [t1, t2], "takes": []}
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, seed=1), box("b", 22, seed=2)])
        project_store.save_current("proj-rb", title="Rollback Film", sequence="seq_rb", timeline=tl1)
        c1 = project_store.save_checkpoint("proj-rb", "Initial", timeline=tl1, sequence="seq_rb")

        # Archive t2 and replace with t3, then delete t2's archived folder on disk.
        now = datetime.datetime(2026, 11, 29, 9, 5, 0)
        rel_t2 = store.move_take(folder, "seg_0002", now)
        t3 = _seg_entry(2, "b", "2026-11-29T09:05:00", seed=3)
        _write_take_files(folder, t3, b"active-t3")
        manifest["segments"] = [t1, t3]
        manifest["takes"] = [{"index": 2, "archived": now.isoformat(timespec="seconds"), "folder": rel_t2}]
        store.write_manifest(folder, manifest)
        shutil.rmtree(os.path.join(folder, rel_t2))

        with self.assertRaises(ValueError):
            project_store.restore_checkpoint("proj-rb", c1["id"])

        # Active seg_0001 and seg_0002 remain untouched, and "Before restore" checkpoint exists.
        self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"active-t1")
        self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"active-t3")
        checkpoints = project_store.list_checkpoints("proj-rb")
        self.assertTrue(any(cp["name"] == "Before restore" for cp in checkpoints))

    def test_checkpoint_restore_rolls_back_mid_swap_oserror(self):
        folder = self._seq_folder("seq_mid")
        t1 = _seg_entry(1, "a", "2026-11-29T09:10:01", seed=1)
        t2 = _seg_entry(2, "b", "2026-11-29T09:10:02", seed=2)
        _write_take_files(folder, t1, b"orig-t1")
        _write_take_files(folder, t2, b"orig-t2")
        manifest = {"version": 1, "name": "seq_mid", "segments": [t1, t2], "takes": []}
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, seed=1), box("b", 22, seed=2)])
        project_store.save_current("proj-mid", title="Mid Rollback", sequence="seq_mid", timeline=tl1)
        c1 = project_store.save_checkpoint("proj-mid", "Original", timeline=tl1, sequence="seq_mid")

        # Replace BOTH t1 and t2 with t1b and t2b.
        now = datetime.datetime(2026, 11, 29, 9, 15, 0)
        rel_t1 = store.move_take(folder, "seg_0001", now)
        rel_t2 = store.move_take(folder, "seg_0002", now)
        t1b = _seg_entry(1, "a", "2026-11-29T09:15:01", seed=11)
        t2b = _seg_entry(2, "b", "2026-11-29T09:15:02", seed=12)
        _write_take_files(folder, t1b, b"new-t1b")
        _write_take_files(folder, t2b, b"new-t2b")
        manifest["segments"] = [t1b, t2b]
        manifest["takes"] = [
            {"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_t1},
            {"index": 2, "archived": now.isoformat(timespec="seconds"), "folder": rel_t2},
        ]
        store.write_manifest(folder, manifest)

        real_put_back = store.put_back_take
        calls = {"n": 0}

        def fail_on_second(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated swap failure")
            return real_put_back(*args, **kwargs)

        with mock.patch.object(store, "put_back_take", side_effect=fail_on_second):
            with self.assertRaises(OSError):
                project_store.restore_checkpoint("proj-mid", c1["id"])

        # Both active takes rolled back cleanly to t1b and t2b, and both original archived takes still exist!
        self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"new-t1b")
        self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"new-t2b")
        archived_created = {t["entry"]["created"] for t in takes.saved_takes(folder) if t["entry"]}
        self.assertEqual(archived_created, {"2026-11-29T09:10:01", "2026-11-29T09:10:02"})

    def test_take_prune_skips_checkpoint_referenced_takes(self):
        folder = self._seq_folder("seq_prune")
        t1 = _seg_entry(1, "a", "2026-11-29T10:00:01", seed=1)
        _write_take_files(folder, t1, b"protected-t1")
        manifest = {"version": 1, "name": "seq_prune", "segments": [t1], "takes": []}
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, seed=1)])
        project_store.save_current("proj-prune", title="Prune Guard", sequence="seq_prune", timeline=tl1)
        project_store.save_checkpoint("proj-prune", "Keep T1", timeline=tl1, sequence="seq_prune")

        # Replace active seg_0001 with T2 (archiving T1) and also archive an unprotected T_unprot.
        now1 = datetime.datetime(2026, 11, 29, 10, 1, 0)
        rel_t1 = store.move_take(folder, "seg_0001", now1)
        t_unprot = _seg_entry(1, "a", "2026-11-29T10:02:00", seed=2)
        _write_take_files(folder, t_unprot, b"unprotected")
        now2 = datetime.datetime(2026, 11, 29, 10, 3, 0)
        rel_unprot = store.move_take(folder, "seg_0001", now2)
        t_active = _seg_entry(1, "a", "2026-11-29T10:04:00", seed=3)
        _write_take_files(folder, t_active, b"active-t3")
        manifest["segments"] = [t_active]
        manifest["takes"] = [
            {"index": 1, "archived": now1.isoformat(timespec="seconds"), "folder": rel_t1},
            {"index": 1, "archived": now2.isoformat(timespec="seconds"), "folder": rel_unprot},
        ]
        store.write_manifest(folder, manifest)

        tl_now = document([box("a", 22, seed=3)])
        res = takes.delete({
            "name": "seq_prune",
            "timeline": json.dumps(tl_now),
            "settings": KNOWN,
            "scope": "other",
            "box": "a",
            "apply": True,
        })
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(res["protected_by_checkpoints"], 1)
        self.assertEqual(res["count"], 1)  # Only unprotected take was deleted
        self.assertTrue(os.path.isdir(os.path.join(folder, rel_t1)))
        self.assertFalse(os.path.isdir(os.path.join(folder, rel_unprot)))

        # Also verify scope="unusable" skips checkpoint-referenced takes even when box is removed.
        res_unusable = takes.delete({
            "name": "seq_prune",
            "timeline": json.dumps(document([box("different_box", 22, seed=99)])),
            "settings": KNOWN,
            "scope": "unusable",
            "apply": True,
        })
        self.assertTrue(res_unusable["ok"], res_unusable)
        self.assertGreaterEqual(res_unusable["protected_by_checkpoints"], 1)
        self.assertEqual(res_unusable["count"], 0)
        self.assertTrue(os.path.isdir(os.path.join(folder, rel_t1)))

    def test_checkpoint_restore_archives_extra_active_take_and_safety_checkpoint_undoes_it(self):
        folder = self._seq_folder("seq_extra")
        t1 = _seg_entry(1, "a", "2026-11-29T10:30:01", seed=1)
        _write_take_files(folder, t1, b"clip-a")
        store.write_manifest(folder, {"version": 1, "name": "seq_extra", "segments": [t1], "takes": []})

        tl1 = document([box("a", 22, seed=1)])
        project_store.save_current("proj-extra", title="Extra Take", sequence="seq_extra", timeline=tl1)
        c1 = project_store.save_checkpoint("proj-extra", "Only A", timeline=tl1, sequence="seq_extra")

        # Add box b and render seg_0002.
        t2 = _seg_entry(2, "b", "2026-11-29T10:35:01", seed=2)
        _write_take_files(folder, t2, b"clip-b")
        store.write_manifest(folder, {"version": 1, "name": "seq_extra", "segments": [t1, t2], "takes": []})
        tl2 = document([box("a", 22, seed=1), box("b", 22, seed=2)])
        project_store.save_current("proj-extra", title="Extra Take", sequence="seq_extra", timeline=tl2)

        # Restoring C1 archives seg_0002 into takes/ and creates "Before restore".
        r1 = project_store.restore_checkpoint("proj-extra", c1["id"])
        self.assertFalse(os.path.exists(os.path.join(folder, "seg_0002.mp4")))
        self.assertEqual([e["created"] for e in store.load_manifest(folder)["segments"]], ["2026-11-29T10:30:01"])

        # Restoring the automatic "Before restore" safety checkpoint brings seg_0002 back!
        safety_id = r1["safety_checkpoint"]["id"]
        project_store.restore_checkpoint("proj-extra", safety_id)
        self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"clip-b")
        self.assertEqual(
            [e["created"] for e in store.load_manifest(folder)["segments"]],
            ["2026-11-29T10:30:01", "2026-11-29T10:35:01"],
        )

    def test_export_import_json_lightweight_and_no_h3c_state_or_timeline_api_mutation(self):
        folder = self._seq_folder("seq_exp")
        t1 = _seg_entry(1, "a", "2026-11-29T11:00:01", seed=1)
        _write_take_files(folder, t1, b"x" * 100_000)  # Large video file that must NOT be in export!
        store.write_manifest(folder, {"version": 1, "name": "seq_exp", "segments": [t1], "takes": []})

        # Seed synthetic legacy h3c_state and managed timeline_api files to verify neither is mutated.
        legacy_dir = self.system_dir / "h3c_state"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        legacy_marker = legacy_dir / "untouched.json"
        legacy_marker.write_text('{"keep": true}', encoding="utf-8")

        managed_dir = self.system_dir / "h3c_timeline_api"
        managed_dir.mkdir(parents=True, exist_ok=True)
        managed_marker = managed_dir / "projects.json"
        managed_marker.write_text('{"managed": true}', encoding="utf-8")

        tl = document(
            [box("a", 22, prompt="Harbor dawn", seed=1)],
            bible={"version": 1, "style": "35mm", "entities": [{"id": "e1", "name": "Elena", "kind": "character"}]},
        )
        project_store.save_current(
            "proj-exp",
            title="Harbor Dawn",
            sequence="seq_exp",
            timeline=tl,
            story_settings={"premise": "Dawn at the harbor", "model": "qwen"},
        )

        exported = project_store.export_json("proj-exp")
        encoded = json.dumps(exported).encode("utf-8")
        self.assertLess(len(encoded), 50_000)
        self.assertIn("timeline", exported)
        self.assertIn("story_settings", exported)
        self.assertIn("bible", exported)
        self.assertEqual(exported["bible"]["style"], "35mm")
        self.assertNotIn("files", exported)
        self.assertNotIn("takes", exported)

        imported = project_store.import_json(exported)
        self.assertNotEqual(imported["id"], "proj-exp")
        self.assertEqual(imported["title"], "Harbor Dawn")
        self.assertEqual(imported["timeline"]["boxes"][0]["prompt"], "Harbor dawn")
        self.assertEqual(imported["story_settings"]["premise"], "Dawn at the harbor")
        self.assertEqual(legacy_marker.read_text(encoding="utf-8"), '{"keep": true}')
        self.assertEqual(managed_marker.read_text(encoding="utf-8"), '{"managed": true}')

    def test_import_legacy_h3c_state_read_only(self):
        legacy_dir = self.system_dir / "h3c_state"
        legacy_dir.mkdir(parents=True, exist_ok=True)

        legacy_tl = document([box("a", 22, prompt="Legacy shot", seed=7)])
        workflow = {
            "id": "graph-legacy-1",
            "nodes": [
                {
                    "id": 1,
                    "type": "H3C_Story",
                    "inputs": [
                        {"name": "state", "widget": {"name": "state"}},
                        {"name": "idea", "widget": {"name": "idea"}},
                    ],
                    "widgets_values": [json.dumps({"title": "Legacy Story", "timeline": "2"}), "Rainy noir"],
                },
                {
                    "id": 2,
                    "type": "H3C_Timeline",
                    "inputs": [
                        {"name": "name", "widget": {"name": "name"}},
                        {"name": "timeline", "widget": {"name": "timeline"}},
                    ],
                    "widgets_values": ["legacy_seq", json.dumps(legacy_tl)],
                },
            ],
            "links": [],
        }
        key = hashlib.sha256(json.dumps(["library", "graph-legacy-1", "library"]).encode()).hexdigest()
        legacy_file = legacy_dir / f"{key}.json"
        legacy_payload = {
            "revision": 3,
            "value": {
                "format": "h3-library",
                "graph": "graph-legacy-1",
                "story": "1",
                "sequence": "legacy_seq",
                "updated": 1732800000.0,
                "workflow_revision": 2,
                "workflow": workflow,
            },
        }
        raw_text = json.dumps(legacy_payload)
        legacy_file.write_text(raw_text, encoding="utf-8")

        imported = project_store.import_legacy_h3c_state()
        self.assertEqual(len(imported), 1)
        migrated = project_store.load_current(imported[0]["id"])
        self.assertIsNotNone(migrated)
        self.assertEqual(migrated["title"], "Legacy Story")
        self.assertEqual(migrated["sequence"], "legacy_seq")
        self.assertEqual(migrated["timeline"]["boxes"][0]["prompt"], "Legacy shot")
        # Legacy file must remain completely untouched on disk.
        self.assertEqual(legacy_file.read_text(encoding="utf-8"), raw_text)
        # Running a second time is idempotent.
        self.assertEqual(project_store.import_legacy_h3c_state(), [])

    def test_duplicate_and_delete_project(self):
        folder = self._seq_folder("seq_dup")
        t1 = _seg_entry(1, "a", "2026-11-29T12:00:01", seed=9)
        _write_take_files(folder, t1, b"dup-video-bytes")
        store.write_manifest(folder, {"version": 1, "name": "seq_dup", "segments": [t1], "takes": []})

        tl = document([box("a", 22, prompt="Dup shot", seed=9)])
        project_store.save_current("proj-dup", title="Original", sequence="seq_dup", timeline=tl)

        copied = project_store.duplicate_project("proj-dup", "Director Cut")
        self.assertNotEqual(copied["id"], "proj-dup")
        self.assertEqual(copied["title"], "Director Cut")
        self.assertNotEqual(copied["sequence"], "seq_dup")
        copied_seq_dir = self.sequences_dir / copied["sequence"]
        self.assertTrue((copied_seq_dir / "seg_0001.mp4").is_file())
        self.assertEqual((copied_seq_dir / "seg_0001.mp4").read_bytes(), b"dup-video-bytes")

        del_res = project_store.delete_project(copied["id"])
        self.assertTrue(del_res["ok"])
        self.assertIsNone(project_store.load_current(copied["id"]))

    def test_timeline_node_exposes_project_id_input_and_execute_param(self):
        schema = timeline_node.H3C_Timeline.define_schema()
        inputs = {item.id: item for item in schema.inputs}
        self.assertIn("project_id", inputs)
        self.assertTrue(inputs["project_id"].optional)
        self.assertTrue(inputs["project_id"].advanced)

        import inspect
        sig = inspect.signature(timeline_node.H3C_Timeline.execute)
        self.assertIn("project_id", sig.parameters)
        self.assertEqual(sig.parameters["project_id"].default, "")

    def test_project_http_routes_end_to_end(self):
        class FakeRequest:
            def __init__(self, body=None, match_info=None, query=None):
                self._body = body
                self.match_info = match_info or {}
                self.query = query or {}

            async def json(self):
                if self._body is None:
                    raise ValueError("no json")
                return self._body

        async def run_flow():
            # Save project
            save_resp = await routes.project_save(FakeRequest(
                body={"title": "Route Film", "sequence": "seq_route", "timeline": document([box("a", 22)])},
                match_info={"id": "proj-route"},
            ))
            self.assertEqual(save_resp.status, 200)
            save_data = json.loads(save_resp.text)
            self.assertEqual(save_data["revision"], 1)

            # List projects
            list_resp = await routes.projects_list(FakeRequest())
            self.assertEqual(list_resp.status, 200)
            self.assertEqual(len(json.loads(list_resp.text)["projects"]), 1)

            # Snapshot
            snap_resp = await routes.project_snapshot(FakeRequest(
                body={"workflow_ui": {"id": "g"}, "workflow_api": {"1": {}}},
                match_info={"id": "proj-route"},
            ))
            self.assertEqual(snap_resp.status, 200)
            self.assertTrue(json.loads(snap_resp.text)["ok"])

            # Load project
            load_resp = await routes.project_load(FakeRequest(match_info={"id": "proj-route"}))
            self.assertEqual(load_resp.status, 200)
            load_data = json.loads(load_resp.text)
            self.assertEqual(load_data["project"]["title"], "Route Film")
            self.assertIn("workflow_snapshot", load_data)

            # Save checkpoint
            cp_resp = await routes.project_checkpoint_save(FakeRequest(
                body={"name": "CP1", "timeline": document([box("a", 22)]), "sequence": "seq_route"},
                match_info={"id": "proj-route"},
            ))
            self.assertEqual(cp_resp.status, 200)
            cid = json.loads(cp_resp.text)["checkpoint"]["id"]

            # Restore checkpoint
            rest_resp = await routes.project_checkpoint_restore(FakeRequest(
                match_info={"id": "proj-route", "cid": cid},
            ))
            self.assertEqual(rest_resp.status, 200)
            self.assertEqual(json.loads(rest_resp.text)["safety_checkpoint"]["name"], "Before restore")

            # Delete checkpoint
            del_cp = await routes.project_checkpoint_delete(FakeRequest(
                match_info={"id": "proj-route", "cid": cid},
            ))
            self.assertEqual(del_cp.status, 200)
            self.assertTrue(json.loads(del_cp.text)["ok"])

            # Duplicate
            dup_resp = await routes.project_duplicate(FakeRequest(
                body={"title": "Copy"},
                match_info={"id": "proj-route"},
            ))
            self.assertEqual(dup_resp.status, 200)
            dup_id = json.loads(dup_resp.text)["project"]["id"]

            # Export + Import
            exp_resp = await routes.project_export(FakeRequest(match_info={"id": "proj-route"}))
            self.assertEqual(exp_resp.status, 200)
            imp_resp = await routes.project_import(FakeRequest(body=json.loads(exp_resp.text)))
            self.assertEqual(imp_resp.status, 200)
            self.assertNotEqual(json.loads(imp_resp.text)["project"]["id"], "proj-route")

            # Migrate legacy (empty)
            mig_resp = await routes.projects_migrate_legacy(FakeRequest())
            self.assertEqual(mig_resp.status, 200)
            self.assertEqual(json.loads(mig_resp.text)["imported"], [])

            # Delete project
            del_proj = await routes.project_delete(FakeRequest(match_info={"id": dup_id}))
            self.assertEqual(del_proj.status, 200)
            self.assertTrue(json.loads(del_proj.text)["ok"])

        asyncio.run(run_flow())

    def test_partial_save_preserves_existing_timeline_when_omitted(self):
        class FakeRequest:
            def __init__(self, body=None, match_info=None):
                self._body = body
                self.match_info = match_info or {}

            async def json(self):
                return self._body

        tl = document([box("a", 22, prompt="Keep this prompt", seed=42)])
        project_store.save_current("proj-partial", title="Old Title", sequence="seq_partial", timeline=tl)

        # Metadata-only save via HTTP route must preserve existing timeline and sequence.
        resp = asyncio.run(routes.project_save(FakeRequest(
            body={"title": "New Title"},
            match_info={"id": "proj-partial"},
        )))
        self.assertEqual(resp.status, 200)
        loaded = project_store.load_current("proj-partial")
        self.assertEqual(loaded["title"], "New Title")
        self.assertEqual(loaded["sequence"], "seq_partial")
        self.assertEqual(loaded["timeline"]["boxes"][0]["prompt"], "Keep this prompt")
        self.assertEqual(loaded["revision"], 2)

    def test_missing_or_non_string_sequence_returns_400_not_500(self):
        class FakeRequest:
            def __init__(self, body=None, match_info=None):
                self._body = body
                self.match_info = match_info or {}

            async def json(self):
                return self._body

        with self.assertRaises(ValueError):
            project_store.save_current("proj-badseq", title="T", sequence=None, timeline={})
        with self.assertRaises(ValueError):
            project_store.save_checkpoint("proj-badseq", "CP", timeline={}, sequence=123)

        # Checkpoint on unsaved project without sequence -> HTTP 400 (never AttributeError/500).
        cp_resp = asyncio.run(routes.project_checkpoint_save(FakeRequest(
            body={"name": "CP without sequence"},
            match_info={"id": "unsaved-proj"},
        )))
        self.assertEqual(cp_resp.status, 400)

        # Non-string sequence on /save -> HTTP 400 (never AttributeError/500).
        save_resp = asyncio.run(routes.project_save(FakeRequest(
            body={"title": "Bad", "sequence": 12345, "timeline": {}},
            match_info={"id": "proj-badseq"},
        )))
        self.assertEqual(save_resp.status, 400)

    def test_save_and_restore_emit_ws_event_with_client_id(self):
        import sys
        import threading
        import types

        emitted = []

        def lock_is_free(lock):
            result = {}

            def probe():
                acquired = lock.acquire(blocking=False)
                result["free"] = acquired
                if acquired:
                    lock.release()

            t = threading.Thread(target=probe)
            t.start()
            t.join(timeout=5)
            return result.get("free", False)

        class FakePromptServer:
            class _Inst:
                @staticmethod
                def send_sync(event, payload, sid=None):
                    emitted.append((
                        event,
                        payload,
                        sid,
                        lock_is_free(project_store.LOCK),
                        lock_is_free(nodes.SEQUENCE_LOCK),
                    ))

            instance = _Inst()

        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = FakePromptServer

        class FakeRequest:
            def __init__(self, body=None, match_info=None, query=None):
                self._body = body
                self.match_info = match_info or {}
                self.query = query or {}

            async def json(self):
                if self._body is None:
                    raise ValueError("no json")
                return self._body

        with mock.patch.dict(sys.modules, {"server": fake_server_mod}):
            # Direct save_current emits h3c-project-updated with client_id
            tl1 = document([box("a", 22, prompt="First")])
            save1 = project_store.save_current(
                "proj-ws",
                title="WS Film",
                sequence="seq_ws",
                timeline=tl1,
                client_id="tab-alpha",
            )
            self.assertEqual(save1["revision"], 1)
            self.assertTrue(save1.get("disk_sig"))
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0][0], "h3c-project-updated")
            self.assertEqual(emitted[0][1], {
                "project_id": "proj-ws",
                "revision": 1,
                "sequence": "seq_ws",
                "title": "WS Film",
                "client_id": "tab-alpha",
            })

            # HTTP /save passes client_id through to WS payload
            tl2 = document([box("a", 22, prompt="Second")])
            save_resp = asyncio.run(routes.project_save(FakeRequest(
                body={"title": "WS Film", "sequence": "seq_ws", "timeline": tl2, "client_id": "tab-beta"},
                match_info={"id": "proj-ws"},
            )))
            self.assertEqual(save_resp.status, 200)
            self.assertEqual(len(emitted), 2)
            self.assertEqual(emitted[1][1], {
                "project_id": "proj-ws",
                "revision": 2,
                "sequence": "seq_ws",
                "title": "WS Film",
                "client_id": "tab-beta",
            })

            # Checkpoint restore via HTTP emits h3c-project-updated with client_id
            cp = project_store.save_checkpoint("proj-ws", "Snap 1", timeline=tl1, sequence="seq_ws")
            rest_resp = asyncio.run(routes.project_checkpoint_restore(FakeRequest(
                body={"client_id": "tab-gamma"},
                match_info={"id": "proj-ws", "cid": cp["id"]},
            )))
            self.assertEqual(rest_resp.status, 200)
            self.assertEqual(len(emitted), 3)
            self.assertEqual(emitted[2][0], "h3c-project-updated")
            self.assertEqual(emitted[2][1], {
                "project_id": "proj-ws",
                "revision": 3,
                "sequence": "seq_ws",
                "title": "WS Film",
                "client_id": "tab-gamma",
            })
            for _, _, _, store_lock_free, seq_lock_free in emitted:
                self.assertTrue(store_lock_free, "_notify_project_updated must run outside project_store.LOCK")
                self.assertTrue(seq_lock_free, "_notify_project_updated must run outside nodes.SEQUENCE_LOCK")

    def test_meta_endpoint_detects_direct_disk_edit_without_revision_bump(self):
        class FakeRequest:
            def __init__(self, match_info=None, query=None):
                self.match_info = match_info or {}
                self.query = query or {}

        tl = document([box("a", 22, prompt="Original on disk")])
        saved = project_store.save_current("proj-disk", title="Disk Film", sequence="seq_disk", timeline=tl)
        self.assertEqual(saved["revision"], 1)

        meta_resp1 = asyncio.run(routes.project_load(FakeRequest(
            match_info={"id": "proj-disk"},
            query={"meta": "1"},
        )))
        self.assertEqual(meta_resp1.status, 200)
        meta1 = json.loads(meta_resp1.text)
        self.assertTrue(meta1["ok"])
        self.assertEqual(meta1["project_id"], "proj-disk")
        self.assertEqual(meta1["revision"], 1)
        self.assertEqual(meta1["sequence"], "seq_disk")
        self.assertNotIn("timeline", meta1)
        self.assertEqual(meta1["disk_sig"], saved["disk_sig"])

        # Simulate external direct edit to current.json on disk WITHOUT bumping revision!
        current_file = Path(project_store.projects_root()) / "proj-disk" / "current.json"
        raw = json.loads(current_file.read_text(encoding="utf-8"))
        raw["timeline"]["boxes"][0]["prompt"] = "Edited directly!"
        current_file.write_text(json.dumps(raw, indent=2), encoding="utf-8")

        meta_resp2 = asyncio.run(routes.project_load(FakeRequest(
            match_info={"id": "proj-disk"},
            query={"meta": "1"},
        )))
        self.assertEqual(meta_resp2.status, 200)
        meta2 = json.loads(meta_resp2.text)
        self.assertEqual(meta2["revision"], 1, "revision was not bumped by external editor")
        self.assertNotEqual(meta2["disk_sig"], meta1["disk_sig"], "disk_sig must change on direct disk edit")

        # load_current also returns the updated disk_sig
        loaded = project_store.load_current("proj-disk")
        self.assertEqual(loaded["disk_sig"], meta2["disk_sig"])
        self.assertEqual(loaded["timeline"]["boxes"][0]["prompt"], "Edited directly!")


if __name__ == "__main__":
    unittest.main()
