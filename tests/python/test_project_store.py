"""Tests for h3_continuity.project_store, lightweight checkpoints, take protection, timeline project_id, and /h3c/projects routes."""

import asyncio
import copy
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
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

        # Stored in studio.sqlite3 without per-project JSON file growth on disk.
        from h3_continuity import studio_db
        self.assertTrue(os.path.isfile(studio_db.db_path()))
        proj_dir = Path(project_store.projects_root()) / "proj-alpha"
        self.assertFalse(proj_dir.exists())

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

        # Workflow snapshot is stored only on explicit save_workflow_snapshot.
        self.assertIsNone(project_store.load_workflow_snapshot("proj-alpha"))
        snap_res = project_store.save_workflow_snapshot("proj-alpha", {"id": "g1", "nodes": []}, {"1": {}})
        self.assertTrue(snap_res["ok"])
        self.assertEqual(project_store.load_workflow_snapshot("proj-alpha")["workflow_ui"], {"id": "g1", "nodes": []})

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

        # Active seg_0001 and seg_0002 remain untouched, and failed Phase 1 validation leaves NO junk "Before restore" checkpoint.
        self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"active-t1")
        self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"active-t3")
        checkpoints = project_store.list_checkpoints("proj-rb")
        self.assertFalse(any(cp["name"] == "Before restore" for cp in checkpoints))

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
        self.assertFalse(any(cp["name"] == "Before restore" for cp in project_store.list_checkpoints("proj-mid")))

    def test_checkpoint_restore_rejects_invalid_prompt_spec_in_phase_1(self):
        folder = self._seq_folder("seq_bad_ps")
        t1 = _seg_entry(1, "a", "2026-11-29T09:20:01", seed=1)
        t2 = _seg_entry(2, "b", "2026-11-29T09:20:02", seed=2)
        _write_take_files(folder, t1, b"orig-t1")
        _write_take_files(folder, t2, b"orig-t2")
        manifest = {"version": 1, "name": "seq_bad_ps", "segments": [t1, t2], "takes": []}
        store.write_manifest(folder, manifest)

        tl_valid = document([box("a", 22, prompt="A1", seed=1), box("b", 22, prompt="B1", seed=2)])
        project_store.save_current("proj-bad-ps", title="Prompt Spec Guard", sequence="seq_bad_ps", timeline=tl_valid)

        # Save a checkpoint whose box has an invalid prompt_spec (save_checkpoint does not run sync_timeline_prompts).
        tl_bad_box = copy.deepcopy(tl_valid)
        tl_bad_box["boxes"][1]["prompt_spec"] = {"invalid_field": "boom"}
        c_bad = project_store.save_checkpoint("proj-bad-ps", "Bad Prompt Spec", timeline=tl_bad_box, sequence="seq_bad_ps")

        # Advance active take seg_0002 to t3 so Phase 2 would have to swap files if Phase 1 did not reject first.
        now = datetime.datetime(2026, 11, 29, 9, 25, 0)
        rel_t2 = store.move_take(folder, "seg_0002", now)
        t3 = _seg_entry(2, "b", "2026-11-29T09:25:00", seed=3)
        _write_take_files(folder, t3, b"active-t3")
        manifest["segments"] = [t1, t3]
        manifest["takes"] = [{"index": 2, "archived": now.isoformat(timespec="seconds"), "folder": rel_t2}]
        store.write_manifest(folder, manifest)

        tl_now = document([box("a", 22, prompt="A1", seed=1), box("b", 22, prompt="B3", seed=3)])
        project_store.save_current("proj-bad-ps", title="Prompt Spec Guard", sequence="seq_bad_ps", timeline=tl_now)

        manifest_before = Path(folder, store.MANIFEST).read_text(encoding="utf-8")
        current_before = project_store.load_current("proj-bad-ps")
        checkpoints_before = project_store.list_checkpoints("proj-bad-ps")

        with mock.patch.object(store, "put_back_take", wraps=store.put_back_take) as put_back_spy:
            with self.assertRaises(ValueError):
                project_store.restore_checkpoint("proj-bad-ps", c_bad["id"])
            put_back_spy.assert_not_called()

        # Active takes, archived takes, manifest.json, studio.sqlite3, and checkpoint list are completely unchanged.
        self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"orig-t1")
        self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"active-t3")
        archived_created = {t["entry"]["created"] for t in takes.saved_takes(folder) if t["entry"]}
        self.assertEqual(archived_created, {"2026-11-29T09:20:02"})
        self.assertEqual(Path(folder, store.MANIFEST).read_text(encoding="utf-8"), manifest_before)
        self.assertEqual(project_store.load_current("proj-bad-ps"), current_before)
        checkpoints_after = project_store.list_checkpoints("proj-bad-ps")
        self.assertEqual(checkpoints_after, checkpoints_before)
        self.assertFalse(any(cp["name"] == "Before restore" for cp in checkpoints_after))

    def test_checkpoint_restore_rolls_back_phase_3_save_current_errors(self):
        for exc_cls, exc_msg in (
            (ValueError, "simulated phase 3 validation error"),
            (sqlite3.OperationalError, "database is locked"),
        ):
            with self.subTest(error=exc_cls.__name__):
                seq = f"seq_p3_{exc_cls.__name__.lower()}"
                pid = f"proj-p3-{exc_cls.__name__.lower()}"
                folder = self._seq_folder(seq)
                t1 = _seg_entry(1, "a", "2026-11-29T09:30:01", seed=1)
                t2 = _seg_entry(2, "b", "2026-11-29T09:30:02", seed=2)
                _write_take_files(folder, t1, b"orig-t1")
                _write_take_files(folder, t2, b"orig-t2")
                manifest = {"version": 1, "name": seq, "segments": [t1, t2], "takes": []}
                store.write_manifest(folder, manifest)

                tl1 = document([box("a", 22, prompt="A1", seed=1), box("b", 22, prompt="B1", seed=2)])
                project_store.save_current(pid, title="Phase 3 Film", sequence=seq, timeline=tl1)
                c1 = project_store.save_checkpoint(pid, "Cut 1", timeline=tl1, sequence=seq)

                # Replace both takes with new active takes t1b and t2b.
                now = datetime.datetime(2026, 11, 29, 9, 35, 0)
                rel_t1 = store.move_take(folder, "seg_0001", now)
                rel_t2 = store.move_take(folder, "seg_0002", now)
                t1b = _seg_entry(1, "a", "2026-11-29T09:35:01", seed=11)
                t2b = _seg_entry(2, "b", "2026-11-29T09:35:02", seed=12)
                _write_take_files(folder, t1b, b"new-t1b")
                _write_take_files(folder, t2b, b"new-t2b")
                manifest["segments"] = [t1b, t2b]
                manifest["takes"] = [
                    {"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_t1},
                    {"index": 2, "archived": now.isoformat(timespec="seconds"), "folder": rel_t2},
                ]
                store.write_manifest(folder, manifest)

                tl2 = document([box("a", 22, prompt="A2", seed=11), box("b", 22, prompt="B2", seed=12)])
                project_store.save_current(pid, title="Phase 3 Film", sequence=seq, timeline=tl2)

                manifest_before = store.load_manifest(folder)
                takes_dirs_before = sorted(os.listdir(os.path.join(folder, "takes")))
                current_before = project_store.load_current(pid)
                checkpoints_before = project_store.list_checkpoints(pid)

                with mock.patch.object(project_store, "save_current", side_effect=exc_cls(exc_msg)):
                    with self.assertRaisesRegex(exc_cls, exc_msg):
                        project_store.restore_checkpoint(pid, c1["id"])

                # Active takes, archived takes, manifest.json, archive folders, DB, and checkpoints all rolled back.
                self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"new-t1b")
                self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"new-t2b")
                archived_created = {t["entry"]["created"] for t in takes.saved_takes(folder) if t["entry"]}
                self.assertEqual(archived_created, {"2026-11-29T09:30:01", "2026-11-29T09:30:02"})
                self.assertEqual(store.load_manifest(folder), manifest_before)
                self.assertEqual(sorted(os.listdir(os.path.join(folder, "takes"))), takes_dirs_before)
                self.assertEqual(project_store.load_current(pid), current_before)
                checkpoints_after = project_store.list_checkpoints(pid)
                self.assertEqual(checkpoints_after, checkpoints_before)
                self.assertFalse(any(cp["name"] == "Before restore" for cp in checkpoints_after))

    def test_checkpoint_restore_rolls_back_on_write_manifest_failure(self):
        folder = self._seq_folder("seq_wm_fail")
        t1 = _seg_entry(1, "a", "2026-11-29T09:40:01", seed=1)
        t2 = _seg_entry(2, "b", "2026-11-29T09:40:02", seed=2)
        _write_take_files(folder, t1, b"orig-t1")
        _write_take_files(folder, t2, b"orig-t2")
        manifest = {"version": 1, "name": "seq_wm_fail", "segments": [t1, t2], "takes": []}
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, prompt="A1", seed=1), box("b", 22, prompt="B1", seed=2)])
        project_store.save_current("proj-wm-fail", title="Manifest Fail", sequence="seq_wm_fail", timeline=tl1)
        c1 = project_store.save_checkpoint("proj-wm-fail", "Cut 1", timeline=tl1, sequence="seq_wm_fail")

        now = datetime.datetime(2026, 11, 29, 9, 45, 0)
        rel_t2 = store.move_take(folder, "seg_0002", now)
        t3 = _seg_entry(2, "b", "2026-11-29T09:45:00", seed=3)
        _write_take_files(folder, t3, b"active-t3")
        manifest["segments"] = [t1, t3]
        manifest["takes"] = [{"index": 2, "archived": now.isoformat(timespec="seconds"), "folder": rel_t2}]
        store.write_manifest(folder, manifest)

        tl2 = document([box("a", 22, prompt="A1", seed=1), box("b", 22, prompt="B3", seed=3)])
        project_store.save_current("proj-wm-fail", title="Manifest Fail", sequence="seq_wm_fail", timeline=tl2)

        manifest_before = store.load_manifest(folder)
        takes_dirs_before = sorted(os.listdir(os.path.join(folder, "takes")))
        checkpoints_before = project_store.list_checkpoints("proj-wm-fail")

        with mock.patch.object(store, "write_manifest", side_effect=OSError("disk full")), \
                mock.patch.object(project_store, "save_current") as save_spy:
            with self.assertRaisesRegex(OSError, "disk full"):
                project_store.restore_checkpoint("proj-wm-fail", c1["id"])
            save_spy.assert_not_called()

        self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"orig-t1")
        self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"active-t3")
        archived_created = {t["entry"]["created"] for t in takes.saved_takes(folder) if t["entry"]}
        self.assertEqual(archived_created, {"2026-11-29T09:40:02"})
        self.assertEqual(store.load_manifest(folder), manifest_before)
        self.assertEqual(sorted(os.listdir(os.path.join(folder, "takes"))), takes_dirs_before)
        self.assertEqual(project_store.list_checkpoints("proj-wm-fail"), checkpoints_before)

    def test_checkpoint_restore_does_not_release_held_files_before_db_commit(self):
        folder = self._seq_folder("seq_held")
        t1 = _seg_entry(1, "a", "2026-11-29T09:50:01", seed=1)
        t2 = _seg_entry(2, "b", "2026-11-29T09:50:02", seed=2)
        _write_take_files(folder, t1, b"orig-t1")
        _write_take_files(folder, t2, b"orig-t2")
        manifest = {"version": 1, "name": "seq_held", "segments": [t1, t2], "takes": []}
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, prompt="A1", seed=1), box("b", 22, prompt="B1", seed=2)])
        project_store.save_current("proj-held", title="Held Guard", sequence="seq_held", timeline=tl1)
        c1 = project_store.save_checkpoint("proj-held", "Cut 1", timeline=tl1, sequence="seq_held")

        now = datetime.datetime(2026, 11, 29, 9, 55, 0)
        rel_t2 = store.move_take(folder, "seg_0002", now)
        t3 = _seg_entry(2, "b", "2026-11-29T09:55:00", seed=3)
        _write_take_files(folder, t3, b"active-t3")
        manifest["segments"] = [t1, t3]
        manifest["takes"] = [{"index": 2, "archived": now.isoformat(timespec="seconds"), "folder": rel_t2}]
        store.write_manifest(folder, manifest)

        tl2 = document([box("a", 22, prompt="A1", seed=1), box("b", 22, prompt="B3", seed=3)])
        project_store.save_current("proj-held", title="Held Guard", sequence="seq_held", timeline=tl2)

        # Seed a held file that would be deleted if write_manifest released held files before save_current committed.
        held_file = Path(folder, "orphan_held.mp4")
        held_file.write_bytes(b"held-bytes")
        store._hold(folder, files=["orphan_held.mp4"])

        with mock.patch.object(project_store, "save_current", side_effect=sqlite3.OperationalError("locked")):
            with self.assertRaises(sqlite3.OperationalError):
                project_store.restore_checkpoint("proj-held", c1["id"])

        # Held file must still exist on disk because Phase 3 DB commit failed.
        self.assertTrue(held_file.exists())

        # Once restore succeeds, held files are released after the DB commit.
        project_store.restore_checkpoint("proj-held", c1["id"])
        self.assertFalse(held_file.exists())

    def test_checkpoint_restore_preserves_primary_error_when_cleanup_fails(self):
        folder = self._seq_folder("seq_cleanup_err")
        t1 = _seg_entry(1, "a", "2026-11-29T09:58:01", seed=1)
        _write_take_files(folder, t1, b"orig-t1")
        manifest = {"version": 1, "name": "seq_cleanup_err", "segments": [t1], "takes": []}
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, prompt="A1", seed=1)])
        project_store.save_current("proj-cleanup-err", title="Cleanup Guard", sequence="seq_cleanup_err", timeline=tl1)
        c1 = project_store.save_checkpoint("proj-cleanup-err", "Cut 1", timeline=tl1, sequence="seq_cleanup_err")

        with mock.patch.object(project_store, "save_current", side_effect=sqlite3.OperationalError("primary lock error")), \
                mock.patch.object(project_store, "delete_checkpoint", side_effect=RuntimeError("secondary cleanup boom")), \
                self.assertLogs(project_store.logger, level="ERROR") as logs:
            with self.assertRaisesRegex(sqlite3.OperationalError, "primary lock error"):
                project_store.restore_checkpoint("proj-cleanup-err", c1["id"])

        self.assertTrue(any("Failed to remove safety checkpoint" in msg for msg in logs.output))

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
        from h3_continuity import studio_db

        # Initialize the DB first so this test exercises the explicit manual import_legacy_h3c_state() path.
        with studio_db.connect():
            pass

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

        # Simulate external direct edit in SQLite WITHOUT bumping revision!
        from h3_continuity import studio_db
        with studio_db.transaction() as db:
            row = db.execute("SELECT timeline_json FROM projects WHERE id = ?", ("proj-disk",)).fetchone()
            edited_tl = json.loads(row["timeline_json"])
            edited_tl["boxes"][0]["prompt"] = "Edited directly!"
            db.execute(
                "UPDATE projects SET timeline_json = ? WHERE id = ?",
                (json.dumps(edited_tl), "proj-disk"),
            )

        meta_resp2 = asyncio.run(routes.project_load(FakeRequest(
            match_info={"id": "proj-disk"},
            query={"meta": "1"},
        )))
        self.assertEqual(meta_resp2.status, 200)
        meta2 = json.loads(meta_resp2.text)
        self.assertEqual(meta2["revision"], 1, "revision was not bumped by external editor")
        self.assertNotEqual(meta2["disk_sig"], meta1["disk_sig"], "disk_sig must change on direct edit")

        # load_current also returns the updated disk_sig
        loaded = project_store.load_current("proj-disk")
        self.assertEqual(loaded["disk_sig"], meta2["disk_sig"])
        self.assertEqual(loaded["timeline"]["boxes"][0]["prompt"], "Edited directly!")

    def test_auto_migration_from_disk_projects_and_settings_is_non_destructive(self):
        from h3_continuity import image_descriptions, story_backend, studio_db

        root = Path(project_store.projects_root())
        root.mkdir(parents=True, exist_ok=True)

        # Seed legacy disk _ai_settings.json & _image_descriptions.json
        ai_file = root / "_ai_settings.json"
        ai_file.write_text(json.dumps({"model": "disk-qwen", "thinking": "medium"}), encoding="utf-8")
        desc_file = root / "_image_descriptions.json"
        desc_file.write_text(
            json.dumps({
                "version": 1,
                "revision": 2,
                "items": {"sha256:123:identity-traits-v1": {"source": "sha256:123", "text": "Red scarf", "format": "identity-traits-v1"}},
            }),
            encoding="utf-8",
        )

        # Seed healthy disk project + snapshot + checkpoint + corrupt checkpoint
        pdir = root / "disk-proj-1"
        (pdir / "checkpoints").mkdir(parents=True, exist_ok=True)
        tl = document([box("a", 22, prompt="Harbor fog", source_take="2026-11-01T00:00:01")])
        cur_file = pdir / "current.json"
        cur_file.write_text(
            json.dumps({
                "version": 1,
                "id": "disk-proj-1",
                "title": "Disk Project",
                "sequence": "seq_disk_mig",
                "updated": 1733000000.0,
                "revision": 4,
                "timeline": tl,
                "story_settings": {"premise": "Foggy harbor"},
            }),
            encoding="utf-8",
        )
        snap_file = pdir / "workflow_snapshot.json"
        snap_file.write_text(
            json.dumps({"version": 1, "id": "disk-proj-1", "revision": 2, "updated": 1733000000.0, "workflow_ui": {"nodes": []}, "workflow_api": {"1": {}}}),
            encoding="utf-8",
        )
        cp_file = pdir / "checkpoints" / "cp_disk_1.json"
        cp_file.write_text(
            json.dumps({
                "version": 1,
                "id": "cp_disk_1",
                "project_id": "disk-proj-1",
                "name": "Disk Cut",
                "created": "2026-11-01T00:05:00+00:00",
                "sequence": "seq_disk_mig",
                "timeline": tl,
                "active_takes": {"a": "2026-11-01T00:00:02"},
            }),
            encoding="utf-8",
        )
        (pdir / "checkpoints" / "cp_corrupt.json").write_text("{broken!!!", encoding="utf-8")

        # Seed corrupt project directory that must be skipped gracefully
        bad_dir = root / "disk-corrupt"
        bad_dir.mkdir(parents=True, exist_ok=True)
        (bad_dir / "current.json").write_text("not-json", encoding="utf-8")

        # First DB access triggers h3c_projects_migrated_v1 automatically
        listed = project_store.list_projects()
        self.assertEqual([p["id"] for p in listed], ["disk-proj-1"])
        self.assertEqual(listed[0]["checkpoints"], 1)

        loaded = project_store.load_current("disk-proj-1")
        self.assertEqual(loaded["title"], "Disk Project")
        self.assertEqual(loaded["revision"], 4)
        self.assertEqual(project_store.load_workflow_snapshot("disk-proj-1")["workflow_api"], {"1": {}})
        self.assertEqual(
            project_store.referenced_takes("seq_disk_mig"),
            {"2026-11-01T00:00:01", "2026-11-01T00:00:02"},
        )
        self.assertIn("disk-proj-1", studio_db.fts_search("Harbor fog"))
        self.assertEqual(story_backend.load_ai_settings()["model"], "disk-qwen")
        self.assertEqual(image_descriptions.lookup("sha256:123")["text"], "Red scarf")

        # Original disk files remain completely untouched!
        self.assertTrue(cur_file.is_file())
        self.assertTrue(snap_file.is_file())
        self.assertTrue(cp_file.is_file())
        self.assertTrue(ai_file.is_file())
        self.assertTrue(desc_file.is_file())

    def test_auto_migration_from_phase1_kv_state_preserves_64hex_library_meta_and_checkpoints(self):
        import sqlite3
        from h3_continuity import library_service, studio_db

        db_file = studio_db.db_path()
        os.makedirs(os.path.dirname(db_file), exist_ok=True)
        conn = sqlite3.connect(db_file)
        conn.executescript(studio_db._SCHEMA_SQL)

        def make_wf(graph, title, seq, prompt):
            tl = document([box("a", 22, prompt=prompt, seed=1)])
            return {
                "id": graph,
                "nodes": [
                    {
                        "id": 1,
                        "type": "H3C_Story",
                        "inputs": [{"name": "state", "widget": {"name": "state"}}],
                        "widgets_values": [json.dumps({"title": title, "timeline": "2"})],
                    },
                    {
                        "id": 2,
                        "type": "H3C_Timeline",
                        "inputs": [
                            {"name": "name", "widget": {"name": "name"}},
                            {"name": "timeline", "widget": {"name": "timeline"}},
                        ],
                        "widgets_values": [seq, json.dumps(tl)],
                    },
                ],
                "links": [],
            }

        # 1) Active Phase-1 story with workflow overlay + rich library_meta (pinned, folder, custom_title)
        h_active = studio_db.key_hash("library", "p1-graph-active", "library")
        h_wf_ov = studio_db.key_hash("workflow", "p1-graph-active", "workflow")
        ov_tl = document([box("a", 22, prompt="Overlaid neon prompt", seed=2)])
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 3, ?, 1733100000.0)",
            (
                h_active,
                "p1-graph-active",
                json.dumps({
                    "format": "h3-library",
                    "graph": "p1-graph-active",
                    "story": "1",
                    "sequence": "seq_p1_active",
                    "updated": 1733100000.0,
                    "workflow": make_wf("p1-graph-active", "Phase 1 Film", "seq_p1_active", "Old prompt"),
                }),
            ),
        )
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'workflow', ?, 'workflow', 2, ?, 1733100005.0)",
            (h_wf_ov, "p1-graph-active", json.dumps({"2/H3C_Timeline/timeline": json.dumps(ov_tl)})),
        )
        conn.execute(
            "INSERT INTO library_folders (name, created) VALUES ('Album', 1733100000.0)"
        )
        conn.execute(
            """
            INSERT INTO library_meta (project_key, folder, pinned, archived, trashed_at, custom_title, origin, content_hash, created, updated)
            VALUES (?, 'Album', 1, 0, NULL, 'Custom Phase1 Title', 'studio', 'oldhash', 1733099000.0, 1733100000.0)
            """,
            (h_active,),
        )

        # 2) Deleted Phase-1 story (must be skipped!)
        h_deleted = studio_db.key_hash("library", "p1-graph-del", "library")
        h_del_tomb = studio_db.key_hash("deleted", "p1-graph-del", "library")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 1, ?, 1733100000.0)",
            (
                h_deleted,
                "p1-graph-del",
                json.dumps({
                    "format": "h3-library",
                    "graph": "p1-graph-del",
                    "story": "1",
                    "sequence": "seq_p1_del",
                    "workflow": make_wf("p1-graph-del", "Deleted Film", "seq_p1_del", "Gone"),
                }),
            ),
        )
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'deleted', ?, 'library', 1, ?, 1733100001.0)",
            (h_del_tomb, "p1-graph-del", json.dumps({"deleted": 1733100001.0})),
        )

        # 3) Phase-1 checkpoint matching parent sequence -> becomes project_checkpoints on h_active
        h_cp_child = studio_db.key_hash("library", "p1-graph-cp-child", "library")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 1, ?, 1733099500.0)",
            (
                h_cp_child,
                "p1-graph-cp-child",
                json.dumps({
                    "format": "h3-library",
                    "graph": "p1-graph-cp-child",
                    "story": "1",
                    "sequence": "seq_p1_active",
                    "checkpoint_name": "Before Color Grade",
                    "workflow": make_wf("p1-graph-cp-child", "Phase 1 Film", "seq_p1_active", "Checkpoint prompt"),
                }),
            ),
        )

        # 4) Orphan Phase-1 checkpoint (no parent project) -> tagged origin='legacy', archived=1
        h_cp_orphan = studio_db.key_hash("library", "p1-graph-cp-orphan", "library")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 1, ?, 1733099000.0)",
            (
                h_cp_orphan,
                "p1-graph-cp-orphan",
                json.dumps({
                    "format": "h3-library",
                    "graph": "p1-graph-cp-orphan",
                    "story": "1",
                    "sequence": "seq_orphan",
                    "checkpoint_name": "Orphan Snap",
                    "workflow": make_wf("p1-graph-cp-orphan", "Orphan Story", "seq_orphan", "Orphan prompt"),
                }),
            ),
        )
        conn.commit()
        conn.close()

        # First RC access migrates everything seamlessly!
        active_list = library_service.list_projects(view="active")["projects"]
        self.assertEqual([p["id"] for p in active_list], [h_active])
        self.assertTrue(active_list[0]["pinned"])
        self.assertEqual(active_list[0]["folder"], "Album")
        self.assertEqual(active_list[0]["display_title"], "Custom Phase1 Title")

        loaded = project_store.load_current(h_active)
        self.assertEqual(loaded["timeline"]["boxes"][0]["prompt"], "Overlaid neon prompt")
        self.assertIsNone(project_store.load_current(h_deleted))

        cps = project_store.list_checkpoints(h_active)
        self.assertEqual(len(cps), 1)
        self.assertEqual(cps[0]["name"], "Before Color Grade")

        archived_list = library_service.list_projects(view="archived")["projects"]
        self.assertEqual([p["id"] for p in archived_list], [h_cp_orphan])
        self.assertEqual(archived_list[0]["origin"], "legacy")
        self.assertTrue(archived_list[0]["archived"])

    def test_delete_project_media_opt_in_and_cross_project_and_native_workflow_guards(self):
        # 1) delete_media=False (default) keeps sequence folder
        f1 = self._seq_folder("seq_keep")
        (Path(f1) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-keep", title="Keep", sequence="seq_keep", timeline=document([box("a", 22)]))
        res1 = project_store.delete_project("p-keep")
        self.assertTrue(res1["ok"])
        self.assertFalse(res1["media_deleted"])
        self.assertTrue(os.path.isdir(f1))

        # 2) delete_media=True deletes unreferenced sequence folder
        f2 = self._seq_folder("seq_del")
        (Path(f2) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-del", title="Del", sequence="seq_del", timeline=document([box("a", 22)]))
        res2 = project_store.delete_project("p-del", delete_media=True)
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["media_deleted"])
        self.assertFalse(os.path.exists(f2))

        # 3) delete_media=True keeps sequence folder if another project shares it
        f3 = self._seq_folder("seq_shared")
        (Path(f3) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-sh1", title="S1", sequence="seq_shared", timeline=document([box("a", 22)]))
        project_store.save_current("p-sh2", title="S2", sequence="seq_shared", timeline=document([box("a", 22)]))
        res3 = project_store.delete_project("p-sh1", delete_media=True)
        self.assertTrue(res3["ok"])
        self.assertFalse(res3["media_deleted"])
        self.assertEqual(res3["media_kept_reason"], "referenced_by_other_project")
        self.assertTrue(os.path.isdir(f3))

        # 4) delete_media=True keeps sequence folder if a saved native workflow references it
        f4 = self._seq_folder("seq_native")
        (Path(f4) / "seg_0001.mp4").write_bytes(b"video")
        wf_dir = self.user_dir / "default" / "workflows"
        wf_dir.mkdir(parents=True, exist_ok=True)
        (wf_dir / "saved_film.json").write_text(
            json.dumps({
                "nodes": [
                    {
                        "id": 7,
                        "type": "H3C_Timeline",
                        "inputs": [{"name": "name", "widget": {"name": "name"}}],
                        "widgets_values": ["seq_native"],
                    }
                ]
            }),
            encoding="utf-8",
        )
        project_store.save_current("p-nat", title="Native", sequence="seq_native", timeline=document([box("a", 22)]))
        res4 = project_store.delete_project("p-nat", delete_media=True)
        self.assertTrue(res4["ok"])
        self.assertFalse(res4["media_deleted"])
        self.assertEqual(res4["media_kept_reason"], "referenced_by_native_workflow")
        self.assertTrue(os.path.isdir(f4))

    def test_import_legacy_deduplicates_identical_copies_and_handles_checkpoints(self):
        from h3_continuity import library_service, studio_db

        # Initialize the DB first so this test exercises the explicit manual import_legacy_h3c_state() path.
        with studio_db.connect():
            pass

        legacy_dir = self.system_dir / "h3c_state"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        tl = document([box("a", 22, prompt="Stellar Jett shot", seed=7)])

        # Write 5 identical legacy copies + 1 checkpoint for the same sequence + 1 orphan checkpoint
        for idx in range(5):
            graph = f"graph-dup-{idx}"
            wf = {
                "id": graph,
                "nodes": [
                    {
                        "id": 1,
                        "type": "H3C_Story",
                        "inputs": [{"name": "state", "widget": {"name": "state"}}],
                        "widgets_values": [json.dumps({"title": "Stellar Jett", "timeline": "2"})],
                    },
                    {
                        "id": 2,
                        "type": "H3C_Timeline",
                        "inputs": [
                            {"name": "name", "widget": {"name": "name"}},
                            {"name": "timeline", "widget": {"name": "timeline"}},
                        ],
                        "widgets_values": ["seq_jett", json.dumps(tl)],
                    },
                ],
                "links": [],
            }
            key = hashlib.sha256(json.dumps(["library", graph, "library"]).encode()).hexdigest()
            (legacy_dir / f"{key}.json").write_text(
                json.dumps({
                    "revision": 1,
                    "value": {
                        "format": "h3-library",
                        "graph": graph,
                        "story": "1",
                        "sequence": "seq_jett",
                        "updated": 1732800000.0 + idx,
                        "workflow": wf,
                    },
                }),
                encoding="utf-8",
            )

        cp_key = hashlib.sha256(json.dumps(["library", "graph-cp-1", "library"]).encode()).hexdigest()
        (legacy_dir / f"{cp_key}.json").write_text(
            json.dumps({
                "revision": 1,
                "value": {
                    "format": "h3-library",
                    "graph": "graph-cp-1",
                    "story": "1",
                    "sequence": "seq_jett",
                    "checkpoint_name": "Draft 1",
                    "updated": 1732800010.0,
                    "workflow": {
                        "id": "graph-cp-1",
                        "nodes": [
                            {"id": 1, "type": "H3C_Story", "inputs": [{"name": "state", "widget": {"name": "state"}}], "widgets_values": [json.dumps({"title": "Stellar Jett", "timeline": "2"})]},
                            {"id": 2, "type": "H3C_Timeline", "inputs": [{"name": "name", "widget": {"name": "name"}}, {"name": "timeline", "widget": {"name": "timeline"}}], "widgets_values": ["seq_jett", json.dumps(tl)]},
                        ],
                    },
                },
            }),
            encoding="utf-8",
        )

        orphan_key = hashlib.sha256(json.dumps(["library", "graph-orphan-cp", "library"]).encode()).hexdigest()
        (legacy_dir / f"{orphan_key}.json").write_text(
            json.dumps({
                "revision": 1,
                "value": {
                    "format": "h3-library",
                    "graph": "graph-orphan-cp",
                    "story": "1",
                    "sequence": "seq_orphan_legacy",
                    "checkpoint_name": "Old Backup",
                    "updated": 1732800011.0,
                    "workflow": {
                        "id": "graph-orphan-cp",
                        "nodes": [
                            {"id": 1, "type": "H3C_Story", "inputs": [{"name": "state", "widget": {"name": "state"}}], "widgets_values": [json.dumps({"title": "Lost Story", "timeline": "2"})]},
                            {"id": 2, "type": "H3C_Timeline", "inputs": [{"name": "name", "widget": {"name": "name"}}, {"name": "timeline", "widget": {"name": "timeline"}}], "widgets_values": ["seq_orphan_legacy", json.dumps(tl)]},
                        ],
                    },
                },
            }),
            encoding="utf-8",
        )

        imported = project_store.import_legacy_h3c_state()
        # Only 1 active project for the 5 identical copies + 1 archived orphan checkpoint!
        active = library_service.list_projects(view="active")["projects"]
        archived = library_service.list_projects(view="archived")["projects"]
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["title"], "Stellar Jett")
        self.assertEqual(len(project_store.list_checkpoints(active[0]["id"])), 1)
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0]["origin"], "legacy")
        self.assertEqual(len(imported), 2)
        # Re-running is idempotent
        self.assertEqual(project_store.import_legacy_h3c_state(), [])

    def test_find_project_by_sequence_and_routes(self):
        from h3_continuity import library_service

        class FakeRequest:
            def __init__(self, match_info=None, query=None):
                self.match_info = match_info or {}
                self.query = query or {}

        project_store.save_current("p-seq1", title="One", sequence="seq_match", timeline=document([box("a", 22)]))
        self.assertEqual(project_store.find_project_by_sequence("seq_match"), "p-seq1")
        self.assertIsNone(project_store.find_project_by_sequence("nonexistent"))

        async def check_routes():
            r1 = await routes.projects_list(FakeRequest(query={"sequence": "seq_match"}))
            self.assertEqual(r1.status, 200)
            self.assertEqual(json.loads(r1.text)["project_id"], "p-seq1")

            r2 = await routes.project_by_sequence(FakeRequest(match_info={"sequence": "seq_match"}))
            self.assertEqual(r2.status, 200)
            self.assertEqual(json.loads(r2.text)["project_id"], "p-seq1")

        asyncio.run(check_routes())

        # Trashed project must NOT be returned for sequence reuse (neither project_id nor projects)!
        library_service.trash_project("p-seq1")
        self.assertIsNone(project_store.find_project_by_sequence("seq_match"))
        trashed_resp = asyncio.run(routes.projects_list(FakeRequest(query={"sequence": "seq_match"})))
        trashed_data = json.loads(trashed_resp.text)
        self.assertIsNone(trashed_data["project_id"])
        self.assertEqual(trashed_data["projects"], [])

    def test_migrated_legacy_checkpoint_restore_preserves_active_renders(self):
        import sqlite3
        from h3_continuity import studio_db

        # Seed active rendered takes on disk for seq_legacy_cp
        folder = self._seq_folder("seq_legacy_cp")
        t1 = _seg_entry(1, "a", "2026-12-01T10:00:01", seed=1)
        br = _bridge_entry("a", "2026-12-01T10:00:02", seed=2)
        lay = _layer_entry("a", "lay1", "2026-12-01T10:00:03", seed=3)
        _write_take_files(folder, t1, b"active-seg-1")
        _write_take_files(folder, br, b"active-bridge-1")
        _write_take_files(folder, lay, b"active-layer-1")
        manifest = {
            "version": 1,
            "name": "seq_legacy_cp",
            "segments": [t1],
            "bridges": [br],
            "layers": [lay],
            "takes": [],
        }
        store.write_manifest(folder, manifest)

        # Seed a Phase-1 kv_state library project + shared-sequence legacy checkpoint before migration
        db_file = studio_db.db_path()
        os.makedirs(os.path.dirname(db_file), exist_ok=True)
        conn = sqlite3.connect(db_file)
        conn.executescript(studio_db._SCHEMA_SQL)

        tl_cur = document([box("a", 22, prompt="Current prompt", seed=1)])
        tl_cp = document([box("a", 22, prompt="Legacy checkpoint prompt", seed=1)])

        def make_wf(graph, seq, tl):
            return {
                "id": graph,
                "nodes": [
                    {
                        "id": 1,
                        "type": "H3C_Story",
                        "inputs": [{"name": "state", "widget": {"name": "state"}}],
                        "widgets_values": [json.dumps({"title": "Rendered Film", "timeline": "2"})],
                    },
                    {
                        "id": 2,
                        "type": "H3C_Timeline",
                        "inputs": [
                            {"name": "name", "widget": {"name": "name"}},
                            {"name": "timeline", "widget": {"name": "timeline"}},
                        ],
                        "widgets_values": [seq, json.dumps(tl)],
                    },
                ],
                "links": [],
            }

        h_proj = studio_db.key_hash("library", "g-render-parent", "library")
        h_cp = studio_db.key_hash("library", "g-render-cp", "library")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 2, ?, 1733200010.0)",
            (
                h_proj,
                "g-render-parent",
                json.dumps({
                    "format": "h3-library",
                    "graph": "g-render-parent",
                    "story": "1",
                    "sequence": "seq_legacy_cp",
                    "workflow": make_wf("g-render-parent", "seq_legacy_cp", tl_cur),
                }),
            ),
        )
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 1, ?, 1733200005.0)",
            (
                h_cp,
                "g-render-cp",
                json.dumps({
                    "format": "h3-library",
                    "graph": "g-render-cp",
                    "story": "1",
                    "sequence": "seq_legacy_cp",
                    "checkpoint_name": "Draft A",
                    "workflow": make_wf("g-render-cp", "seq_legacy_cp", tl_cp),
                }),
            ),
        )
        conn.commit()
        conn.close()

        cps = project_store.list_checkpoints(h_proj)
        self.assertEqual(len(cps), 1)
        self.assertIsNone(cps[0]["active_takes"])
        with studio_db.connect() as db:
            raw_at = db.execute(
                "SELECT active_takes_json FROM project_checkpoints WHERE id = ?", (cps[0]["id"],)
            ).fetchone()["active_takes_json"]
            self.assertEqual(raw_at, "null")

        # Restoring migrated legacy checkpoint restores timeline ONLY and keeps ALL active renders intact!
        restored = project_store.restore_checkpoint(h_proj, cps[0]["id"])
        self.assertEqual(restored["project"]["timeline"]["boxes"][0]["prompt"], "Legacy checkpoint prompt")
        after_manifest = store.load_manifest(folder)
        self.assertEqual([e["created"] for e in after_manifest["segments"]], ["2026-12-01T10:00:01"])
        self.assertEqual([e["created"] for e in after_manifest["bridges"]], ["2026-12-01T10:00:02"])
        self.assertEqual([e["created"] for e in after_manifest["layers"]], ["2026-12-01T10:00:03"])
        self.assertEqual(after_manifest["takes"], [])
        self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"active-seg-1")

        # Also test manual import_legacy_h3c_state() checkpoint stores active_takes_json = "null" and preserves renders
        legacy_dir = self.system_dir / "h3c_state"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        h_cp2 = studio_db.key_hash("library", "g-render-cp-2", "library")
        tl_cp2 = document([box("a", 22, prompt="Manual import cp prompt", seed=1)])
        (legacy_dir / f"{h_cp2}.json").write_text(
            json.dumps({
                "revision": 1,
                "value": {
                    "format": "h3-library",
                    "graph": "g-render-cp-2",
                    "story": "1",
                    "sequence": "seq_legacy_cp",
                    "checkpoint_name": "Draft B",
                    "workflow": make_wf("g-render-cp-2", "seq_legacy_cp", tl_cp2),
                },
            }),
            encoding="utf-8",
        )
        project_store.import_legacy_h3c_state()
        cp_b = next(c for c in project_store.list_checkpoints(h_proj) if c["name"] == "Draft B")
        self.assertIsNone(cp_b["active_takes"])
        restored_b = project_store.restore_checkpoint(h_proj, cp_b["id"])
        self.assertEqual(restored_b["project"]["timeline"]["boxes"][0]["prompt"], "Manual import cp prompt")
        self.assertEqual([e["created"] for e in store.load_manifest(folder)["segments"]], ["2026-12-01T10:00:01"])

        # Native RC checkpoint created on an unrendered sequence (active_takes == {}) STILL displaces later renders!
        unrendered_folder = self._seq_folder("seq_native_empty")
        tl_empty = document([box("a", 22, prompt="Empty state", seed=1)])
        project_store.save_current("proj-native-empty", title="Native Empty", sequence="seq_native_empty", timeline=tl_empty)
        cp_empty = project_store.save_checkpoint("proj-native-empty", "Unrendered Snap", timeline=tl_empty, sequence="seq_native_empty")
        self.assertEqual(cp_empty["active_takes"], {})
        t_later = _seg_entry(1, "a", "2026-12-01T11:00:01", seed=1)
        _write_take_files(unrendered_folder, t_later, b"later-render")
        store.write_manifest(unrendered_folder, {"version": 1, "name": "seq_native_empty", "segments": [t_later], "takes": []})
        project_store.restore_checkpoint("proj-native-empty", cp_empty["id"])
        self.assertEqual(store.load_manifest(unrendered_folder)["segments"], [])
        self.assertEqual(len(store.load_manifest(unrendered_folder)["takes"]), 1)

    def test_upgrade_preserves_story_metadata_names_cache_dedupe_v18_checkpoints_and_agent_projects(self):
        import sqlite3
        from h3_continuity import image_descriptions, library_service, studio_db
        from h3_continuity.agent_api import projects

        # Step 2 disk project already imported in 2.0-rc (must NOT be duplicated by Step 3 kv_state!)
        h_dedup = studio_db.key_hash("library", "g-rc-dedup", "library")
        rc_proj_dir = self.system_dir / "h3c_projects" / f"legacy_{h_dedup[:48]}"
        rc_proj_dir.mkdir(parents=True, exist_ok=True)
        (rc_proj_dir / "current.json").write_text(
            json.dumps({
                "id": f"legacy_{h_dedup[:48]}",
                "title": "Already Imported RC",
                "sequence": "seq_rc_dedup",
                "revision": 2,
                "timeline": document([box("a", 22, prompt="RC edited prompt", seed=1)]),
                "story_settings": {"legacy_source_id": h_dedup, "legacy_graph": "g-rc-dedup"},
            }),
            encoding="utf-8",
        )

        # Pre-seed v1.8 studio.sqlite3 (kv_state, agent_projects, library_meta, library_folders)
        db_file = studio_db.db_path()
        os.makedirs(os.path.dirname(db_file), exist_ok=True)
        conn = sqlite3.connect(db_file)
        conn.executescript(studio_db._SCHEMA_SQL)

        def make_rich_wf(graph, title, seq, boxes, *, idea="", guide="", template="", idea_images="[]", sheet="", outline=None):
            tl = document(boxes)
            return {
                "id": graph,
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
                                "title": title,
                                "timeline": "2",
                                "sheet": sheet,
                                "outline": outline or [],
                            }),
                            idea,
                            guide,
                            template,
                            idea_images,
                        ],
                    },
                    {
                        "id": 2,
                        "type": "H3C_Timeline",
                        "inputs": [
                            {"name": "name", "widget": {"name": "name"}},
                            {"name": "timeline", "widget": {"name": "timeline"}},
                        ],
                        "widgets_values": [seq, json.dumps(tl)],
                    },
                ],
                "links": [],
            }

        # 1) Regular story with rich Story metadata + story_names alias + matching agent_projects API snapshot
        h_main = studio_db.key_hash("library", "g-v18-main", "library")
        b1 = box("b1", 22, prompt="Opening street", seed=1)
        b2 = box("b2", 22, prompt="Existing beat shot", seed=2)
        b2["beat"] = "Keep existing beat"
        wf_main = make_rich_wf(
            "g-v18-main",
            "Midnight   Train",
            "seq_v18_main",
            [b1, b2],
            idea="Two strangers meet on a snowbound sleeper train.",
            guide="Anamorphic lens, cool tungsten interior.",
            template="drama-3act",
            idea_images=json.dumps([{"filename": "train.png"}]),
            sheet="Carriage 4 has frosted windows.",
            outline=[
                {"box": "b1", "beat": "Boarding the midnight sleeper"},
                {"box": "b2", "beat": "Should not overwrite existing beat"},
            ],
        )
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 3, ?, 1733300010.0)",
            (
                h_main,
                "g-v18-main",
                json.dumps({
                    "format": "h3-library",
                    "graph": "g-v18-main",
                    "story": "1",
                    "sequence": "seq_v18_main",
                    "workflow": wf_main,
                }),
            ),
        )
        # Same g-rc-dedup in kv_state (must be skipped because Step 2 already imported legacy_source_id == h_dedup)
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 1, ?, 1733300001.0)",
            (
                h_dedup,
                "g-rc-dedup",
                json.dumps({
                    "format": "h3-library",
                    "graph": "g-rc-dedup",
                    "story": "1",
                    "sequence": "seq_rc_dedup",
                    "workflow": make_rich_wf("g-rc-dedup", "Old Copy", "seq_rc_dedup", [box("a", 22, prompt="Old", seed=1)]),
                }),
            ),
        )
        # story_names alias for "midnight train" -> "Orient Sleeper"
        h_names = studio_db.key_hash("names", "library", "names")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'names', 'library', 'names', 2, ?, 1733300011.0)",
            (h_names, json.dumps({"format": "h3-names", "names": {"midnight train": "Orient Sleeper"}})),
        )
        # image-descriptions cache in kv_state
        h_img = studio_db.key_hash("workflow", "image-descriptions", "cache")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'workflow', 'image-descriptions', 'cache', 7, ?, 1733300012.0)",
            (
                h_img,
                json.dumps({
                    "sha256:train:identity-traits-v1": {
                        "source": "sha256:train",
                        "text": "Brass conductor lantern.",
                        "format": "identity-traits-v1",
                    }
                }),
            ),
        )

        # 2) v1.8 cloned checkpoint with source_graph + its OWN sequence + existing library_meta (pinned, folder, NOT archived)
        h_v18_cp = studio_db.key_hash("library", "g-v18-cp-own", "library")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 1, ?, 1733300020.0)",
            (
                h_v18_cp,
                "g-v18-cp-own",
                json.dumps({
                    "format": "h3-library",
                    "graph": "g-v18-cp-own",
                    "source_graph": "g-v18-main",
                    "story": "1",
                    "sequence": "seq_v18_cp_cloned",
                    "checkpoint_name": "Director Cut",
                    "workflow": make_rich_wf("g-v18-cp-own", "Midnight Train", "seq_v18_cp_cloned", [box("a", 22, prompt="Cloned cp", seed=1)]),
                }),
            ),
        )
        conn.execute("INSERT INTO library_folders (name, created) VALUES ('Cuts', 1733300020.0)")
        conn.execute(
            """
            INSERT INTO library_meta (project_key, folder, pinned, archived, trashed_at, custom_title, origin, content_hash, created, updated)
            VALUES (?, 'Cuts', 1, 0, NULL, '', 'checkpoint', 'cphash', 1733300020.0, 1733300020.0)
            """,
            (h_v18_cp,),
        )

        # 3) Cloned checkpoint with source_graph + OWN sequence, NO prior library_meta -> standalone, NOT force-archived
        h_v17_cp = studio_db.key_hash("library", "g-v17-cp-own", "library")
        conn.execute(
            "INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated) VALUES (?, 'library', ?, 'library', 1, ?, 1733300018.0)",
            (
                h_v17_cp,
                "g-v17-cp-own",
                json.dumps({
                    "format": "h3-library",
                    "graph": "g-v17-cp-own",
                    "source_graph": "g-v18-main",
                    "story": "1",
                    "sequence": "seq_v17_cp_cloned",
                    "checkpoint_name": "Alt Ending",
                    "workflow": make_rich_wf("g-v17-cp-own", "Midnight Train", "seq_v17_cp_cloned", [box("a", 22, prompt="Alt end", seed=1)]),
                }),
            ),
        )

        # 4) Matching agent_projects row for g-v18-main + standalone MCP agent_projects row
        api_main = {
            "2": {
                "class_type": "H3C_Timeline",
                "inputs": {
                    "name": "seq_v18_main",
                    "timeline": wf_main["nodes"][1]["widgets_values"][1],
                },
            },
            "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["2", 3]}},
        }
        conn.execute(
            "INSERT INTO agent_projects (graph_hash, graph, value_json, updated) VALUES (?, ?, ?, 1733300015.0)",
            (
                hashlib.sha256("g-v18-main".encode()).hexdigest(),
                "g-v18-main",
                json.dumps({
                    "target": {"kind": "native", "graph": "g-v18-main", "timeline_node": "2", "story_node": "1"},
                    "revision": 4,
                    "workflow_ui": wf_main,
                    "workflow_api": api_main,
                    "document_extra": {"custom_note": "keep-extra"},
                }),
            ),
        )
        standalone_tl = document([box("s1", 22, prompt="MCP standalone shot", seed=5)])
        standalone_tl["story"] = {"title": "MCP Native Film"}
        standalone_ui = {
            "id": "g-mcp-only",
            "nodes": [
                {
                    "id": 7,
                    "type": "H3C_Timeline",
                    "inputs": [
                        {"name": "name", "widget": {"name": "name"}},
                        {"name": "timeline", "widget": {"name": "timeline"}},
                    ],
                    "widgets_values": ["seq_mcp_only", json.dumps(standalone_tl)],
                }
            ],
            "links": [],
        }
        standalone_api = {
            "7": {"class_type": "H3C_Timeline", "inputs": {"name": "seq_mcp_only", "timeline": json.dumps(standalone_tl)}},
            "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": ["7", 3]}},
        }
        standalone_hash = hashlib.sha256("g-mcp-only".encode()).hexdigest()
        conn.execute(
            "INSERT INTO agent_projects (graph_hash, graph, value_json, updated) VALUES (?, ?, ?, 1733300025.0)",
            (
                standalone_hash,
                "g-mcp-only",
                json.dumps({
                    "target": {"kind": "native", "graph": "g-mcp-only", "timeline_node": "7"},
                    "revision": 2,
                    "workflow_ui": standalone_ui,
                    "workflow_api": standalone_api,
                }),
            ),
        )
        conn.commit()
        conn.close()

        # Verify everything after auto-migration!
        all_items = {p["id"]: p for p in library_service.list_projects(view="all")["projects"]}

        # Step 3c dedupe: ONLY the Step-2 project exists for g-rc-dedup (NOT h_dedup)
        self.assertIn(f"legacy_{h_dedup[:48]}", all_items)
        self.assertNotIn(h_dedup, all_items)

        # Story metadata + outline beats + story_names alias
        loaded_main = project_store.load_current(h_main)
        self.assertEqual(loaded_main["title"], "Orient Sleeper")
        self.assertEqual(all_items[h_main]["display_title"], "Orient Sleeper")
        self.assertEqual(studio_db.meta_get(h_main)["custom_title"], "Orient Sleeper")
        self.assertEqual(loaded_main["timeline"]["story"]["title"], "Orient Sleeper")
        self.assertEqual(loaded_main["timeline"]["story"]["premise"], "Two strangers meet on a snowbound sleeper train.")
        self.assertEqual(loaded_main["timeline"]["story"]["rules"], "Anamorphic lens, cool tungsten interior.")
        self.assertEqual(loaded_main["timeline"]["story"]["template"], "drama-3act")
        self.assertEqual(loaded_main["timeline"]["story"]["idea_images"], [{"filename": "train.png"}])
        self.assertEqual(loaded_main["timeline"]["story"]["continuity_notes"], "Carriage 4 has frosted windows.")
        self.assertEqual(loaded_main["timeline"]["boxes"][0]["beat"], "Boarding the midnight sleeper")
        self.assertEqual(loaded_main["timeline"]["boxes"][1]["beat"], "Keep existing beat")

        # Step 3b image-descriptions cache
        img_setting = studio_db.setting_get("image_descriptions")
        self.assertEqual(img_setting["version"], 1)
        self.assertEqual(img_setting["revision"], 7)
        self.assertEqual(image_descriptions.lookup("sha256:train")["text"], "Brass conductor lantern.")

        # Step 3d v1.8 cloned checkpoints stay standalone and preserve library_meta (NOT force-archived!)
        self.assertIn(h_v18_cp, all_items)
        self.assertFalse(all_items[h_v18_cp]["archived"])
        self.assertTrue(all_items[h_v18_cp]["pinned"])
        self.assertEqual(all_items[h_v18_cp]["folder"], "Cuts")
        self.assertEqual(all_items[h_v18_cp]["origin"], "checkpoint")
        self.assertIn(h_v17_cp, all_items)
        self.assertFalse(all_items[h_v17_cp]["archived"])

        # Step 3e agent_projects: merged into h_main AND standalone created for g-mcp-only
        main_view = projects.read({"kind": "native", "project_id": h_main, "timeline_node": "2"})
        self.assertTrue(main_view["execution_ready"])
        self.assertEqual(json.loads(main_view["document_json"])["custom_note"], "keep-extra")

        self.assertIn(standalone_hash, all_items)
        self.assertEqual(all_items[standalone_hash]["origin"], "agent")
        self.assertEqual(all_items[standalone_hash]["title"], "MCP Native Film")
        mcp_view = projects.read({"kind": "native", "project_id": standalone_hash, "timeline_node": "7"})
        self.assertTrue(mcp_view["execution_ready"])

    def test_project_store_operations_use_per_sequence_lock_not_global_sequence_lock(self):
        import threading

        folder_a = self._seq_folder("seq_lock_a")
        folder_b = self._seq_folder("seq_lock_b")
        tl_a = document([box("a", 22, prompt="Shot A", seed=1)])
        tl_b = document([box("a", 22, prompt="Shot B", seed=2)])
        project_store.save_current("proj-lock-a", title="Lock A", sequence="seq_lock_a", timeline=tl_a)
        project_store.save_current("proj-lock-b", title="Lock B", sequence="seq_lock_b", timeline=tl_b)

        locked_folders: list[str] = []
        real_sequence_lock = nodes.sequence_lock

        def spy_sequence_lock(folder):
            locked_folders.append(os.path.normcase(os.path.abspath(str(folder))))
            return real_sequence_lock(folder)

        # Hold BOTH global nodes.SEQUENCE_LOCK and sequence_lock(folder_b) on another thread:
        # operations on seq_lock_a must NEVER deadlock or block!
        held = threading.Event()
        release = threading.Event()

        def hold_other_locks():
            with nodes.SEQUENCE_LOCK, real_sequence_lock(folder_b):
                held.set()
                release.wait(timeout=5)

        holder = threading.Thread(target=hold_other_locks, daemon=True)
        holder.start()
        self.assertTrue(held.wait(timeout=2))
        try:
            with mock.patch.object(nodes, "sequence_lock", side_effect=spy_sequence_lock):
                cp = project_store.save_checkpoint("proj-lock-a", "Snap A", timeline=tl_a, sequence="seq_lock_a")
                project_store.restore_checkpoint("proj-lock-a", cp["id"])
                dup = project_store.duplicate_project("proj-lock-a", "Lock A Copy")
                project_store.delete_project(dup["id"])
        finally:
            release.set()
            holder.join(timeout=5)
        self.assertFalse(holder.is_alive())

        norm_a = os.path.normcase(os.path.abspath(folder_a))
        self.assertGreaterEqual(locked_folders.count(norm_a), 3)

    def test_duplicate_and_import_sync_timeline_story_title(self):
        tl = document([box("a", 22, prompt="Scene 1", seed=1)])
        tl["story"] = {"title": "My Film", "premise": "Keep premise"}
        project_store.save_current("proj-story-dup", title="My Film", sequence="seq_story_dup", timeline=tl)

        copied = project_store.duplicate_project("proj-story-dup", "My Film (Copy)")
        self.assertEqual(copied["title"], "My Film (Copy)")
        self.assertEqual(copied["timeline"]["story"]["title"], "My Film (Copy)")
        self.assertEqual(copied["timeline"]["story"]["premise"], "Keep premise")

        # First edit without explicit title must NOT revert to "My Film"
        edited_tl = copy.deepcopy(copied["timeline"])
        edited_tl["boxes"][0]["prompt"] = "Scene 1 edited"
        project_store.save_current(copied["id"], title=None, sequence=copied["sequence"], timeline=edited_tl)
        reloaded = project_store.load_current(copied["id"])
        self.assertEqual(reloaded["title"], "My Film (Copy)")
        self.assertEqual(reloaded["timeline"]["story"]["title"], "My Film (Copy)")

        # import_json also syncs timeline["story"]["title"] to imported title
        exported = project_store.export_json("proj-story-dup")
        exported["metadata"]["title"] = "Imported Cut"
        imported = project_store.import_json(exported)
        self.assertEqual(imported["title"], "Imported Cut")
        self.assertEqual(imported["timeline"]["story"]["title"], "Imported Cut")
        self.assertEqual(imported["timeline"]["story"]["premise"], "Keep premise")

    def test_delete_project_media_kept_when_other_project_checkpoint_references_sequence(self):
        f_shared = self._seq_folder("seq_cp_guarded")
        (Path(f_shared) / "seg_0001.mp4").write_bytes(b"video")

        project_store.save_current("proj-owner", title="Owner", sequence="seq_cp_guarded", timeline=document([box("a", 22)]))
        project_store.save_current("proj-other", title="Other", sequence="seq_other_own", timeline=document([box("a", 22)]))
        # proj-other holds a checkpoint referencing seq_cp_guarded!
        project_store.save_checkpoint("proj-other", "Old Seq Snap", timeline=document([box("a", 22)]), sequence="seq_cp_guarded")

        res = project_store.delete_project("proj-owner", delete_media=True)
        self.assertTrue(res["ok"])
        self.assertFalse(res["media_deleted"])
        self.assertEqual(res["media_kept_reason"], "referenced_by_other_project")
        self.assertTrue(os.path.isdir(f_shared))

    def test_save_current_dedupes_identical_payload_on_stale_expected_revision(self):
        tl = document([box("a", 22, prompt="Raincoat beat", seed=42)])
        tl["reference_preparation"] = {
            "version": 1,
            "generate": {"cast": True, "locations": False, "props": False},
            "assets": [{"key": "entity:e24", "category": "cast", "role": "character", "candidates": []}],
            "requests": [{"request_id": "r24", "prompt_id": "p24", "state": "complete"}],
        }
        r1 = project_store.save_current(
            "proj-dedupe",
            title="Two Seconds Behind",
            sequence="seq_dedupe",
            timeline=tl,
            story_settings={"premise": "Two seconds lag"},
        )
        self.assertEqual(r1["revision"], 1)

        # Second browser concurrently writes the exact same state (different key order) with stale expected_revision=0.
        reordered_tl = {
            "reference_preparation": {
                "requests": [{"state": "complete", "prompt_id": "p24", "request_id": "r24"}],
                "assets": [{"candidates": [], "role": "character", "category": "cast", "key": "entity:e24"}],
                "generate": {"props": False, "locations": False, "cast": True},
                "version": 1,
            },
            "boxes": tl["boxes"],
            "prompt": tl["prompt"],
            "version": tl["version"],
        }
        deduped = project_store.save_current(
            "proj-dedupe",
            title="Two Seconds Behind",
            sequence="seq_dedupe",
            timeline=reordered_tl,
            story_settings={"premise": "Two seconds lag"},
            expected_revision=0,
        )
        self.assertNotIn("conflict", deduped)
        self.assertTrue(deduped.get("deduped"))
        self.assertEqual(deduped["revision"], 1)
        self.assertEqual(deduped["disk_sig"], r1["disk_sig"])

        # Differing payload with stale expected_revision still returns a real conflict.
        diff_tl = copy.deepcopy(tl)
        diff_tl["boxes"][0]["prompt"] = "Edited elsewhere"
        conflict = project_store.save_current(
            "proj-dedupe",
            title="Two Seconds Behind",
            sequence="seq_dedupe",
            timeline=diff_tl,
            expected_revision=0,
        )
        self.assertTrue(conflict.get("conflict"))
        self.assertEqual(conflict["revision"], 1)

    def test_list_projects_by_sequence_and_normcase_semantics(self):
        from h3_continuity import library_service

        class FakeRequest:
            def __init__(self, query=None):
                self.query = query or {}

        self.assertEqual(project_store.list_projects_by_sequence(""), [])
        self.assertEqual(project_store.list_projects_by_sequence("   "), [])

        project_store.save_current("p-lower", title="Lower", sequence="seq_case", timeline=document([box("a", 22)]))
        project_store.save_current("p-upper", title="Upper", sequence="Seq_Case", timeline=document([box("a", 22)]))
        project_store.save_current("p-other", title="Other", sequence="seq_other", timeline=document([box("a", 22)]))
        project_store.save_current("p-trashed", title="Trashed", sequence="SEQ_CASE", timeline=document([box("a", 22)]))
        library_service.trash_project("p-trashed")

        # list_projects_by_sequence matches case-insensitively, excludes trash, and matches list_projects() shape.
        by_seq = project_store.list_projects_by_sequence("  sEq_CaSe ")
        self.assertEqual({p["id"] for p in by_seq}, {"p-lower", "p-upper"})
        all_by_id = {p["id"]: p for p in project_store.list_projects()}
        for item in by_seq:
            self.assertEqual(item, all_by_id[item["id"]])

        # find_project_by_sequence preserves os.path.normcase semantics.
        if os.path.normcase("Seq_Case") != os.path.normcase("seq_case"):
            self.assertEqual(project_store.find_project_by_sequence("seq_case"), "p-lower")
            self.assertEqual(project_store.find_project_by_sequence("Seq_Case"), "p-upper")
            self.assertIsNone(project_store.find_project_by_sequence("SEQ_CASE"))
        else:
            self.assertIn(project_store.find_project_by_sequence("SEQ_CASE"), {"p-lower", "p-upper"})

        # GET /h3c/projects?sequence= keeps case-insensitive project listing alongside normcase project_id.
        resp = asyncio.run(routes.projects_list(FakeRequest(query={"sequence": "SEQ_CASE"})))
        self.assertEqual(resp.status, 200)
        payload = json.loads(resp.text)
        self.assertEqual({p["id"] for p in payload["projects"]}, {"p-lower", "p-upper"})
        self.assertEqual(payload["project_id"], project_store.find_project_by_sequence("SEQ_CASE"))

    def test_checkpoint_restore_handles_same_second_created_timestamps_across_targets(self):
        folder = self._seq_folder("seq_same_sec")
        shared_ts = "2026-11-29T10:00:00"
        t_a = _seg_entry(1, "a", shared_ts, seed=101)
        t_b = _seg_entry(2, "b", shared_ts, seed=202)
        b_b = _bridge_entry("b", shared_ts, seed=303)
        l_a = _layer_entry("a", "layer_a2", shared_ts, seed=404)
        p_1 = {
            "patch": "patch_1",
            "stem": "patch@patch_1",
            "frames": 22,
            "created": shared_ts,
            "video": {"file": "patch@patch_1.mp4"},
            "timeline": {"patch": "patch_1", "seed": 505},
        }
        _write_take_files(folder, t_a, b"orig-box-a")
        _write_take_files(folder, t_b, b"orig-box-b")
        _write_take_files(folder, b_b, b"orig-bridge-b")
        _write_take_files(folder, l_a, b"orig-layer-a2")
        _write_take_files(folder, p_1, b"orig-patch-1")

        manifest = {
            "version": 1,
            "name": "seq_same_sec",
            "segments": [t_a, t_b],
            "bridges": [b_b],
            "layers": [l_a],
            "patches": [p_1],
            "takes": [],
        }
        store.write_manifest(folder, manifest)

        tl1 = document([box("a", 22, prompt="A1", seed=101), box("b", 22, prompt="B1", seed=202)])
        project_store.save_current("proj-same-sec", title="Same Second", sequence="seq_same_sec", timeline=tl1)
        cp1 = project_store.save_checkpoint("proj-same-sec", "SameSec CP", timeline=tl1, sequence="seq_same_sec")

        # Archive all original takes and replace them with newer takes.
        now = datetime.datetime(2026, 11, 29, 10, 5, 0)
        rel_a = store.move_take(folder, t_a["stem"], now)
        rel_b = store.move_take(folder, t_b["stem"], now)
        rel_br = store.move_take(folder, b_b["stem"], now)
        rel_l = store.move_take(folder, l_a["stem"], now)
        rel_p = store.move_take(folder, p_1["stem"], now)

        new_ts = "2026-11-29T10:05:00"
        t_a2 = _seg_entry(1, "a", new_ts, seed=111)
        t_b2 = _seg_entry(2, "b", new_ts, seed=222)
        b_b2 = _bridge_entry("b", new_ts, seed=333)
        l_a2 = _layer_entry("a", "layer_a2", new_ts, seed=444)
        p_12 = {
            "patch": "patch_1",
            "stem": "patch@patch_1",
            "frames": 22,
            "created": new_ts,
            "video": {"file": "patch@patch_1.mp4"},
            "timeline": {"patch": "patch_1", "seed": 555},
        }
        _write_take_files(folder, t_a2, b"new-box-a")
        _write_take_files(folder, t_b2, b"new-box-b")
        _write_take_files(folder, b_b2, b"new-bridge-b")
        _write_take_files(folder, l_a2, b"new-layer-a2")
        _write_take_files(folder, p_12, b"new-patch-1")

        manifest["segments"] = [t_a2, t_b2]
        manifest["bridges"] = [b_b2]
        manifest["layers"] = [l_a2]
        manifest["patches"] = [p_12]
        manifest["takes"] = [
            {"index": 1, "archived": new_ts, "folder": rel_a},
            {"index": 2, "archived": new_ts, "folder": rel_b},
            {"bridge": "b", "archived": new_ts, "folder": rel_br},
            {"layer": "layer_a2", "archived": new_ts, "folder": rel_l},
            {"patch": "patch_1", "archived": new_ts, "folder": rel_p},
        ]
        store.write_manifest(folder, manifest)

        tl2 = document([box("a", 22, prompt="A2", seed=111), box("b", 22, prompt="B2", seed=222)])
        project_store.save_current("proj-same-sec", title="Same Second", sequence="seq_same_sec", timeline=tl2)

        # Restore cp1: every target sharing `shared_ts` must restore cleanly without stem conflicts.
        restored = project_store.restore_checkpoint("proj-same-sec", cp1["id"])
        self.assertEqual(restored["project"]["timeline"]["boxes"][0]["prompt"], "A1")
        self.assertEqual(restored["project"]["timeline"]["boxes"][1]["prompt"], "B1")
        self.assertEqual(Path(folder, "seg_0001.mp4").read_bytes(), b"orig-box-a")
        self.assertEqual(Path(folder, "seg_0002.mp4").read_bytes(), b"orig-box-b")
        self.assertEqual(Path(folder, "bridge@b.mp4").read_bytes(), b"orig-bridge-b")
        self.assertEqual(Path(folder, "layer@layer_a2.mp4").read_bytes(), b"orig-layer-a2")
        self.assertEqual(Path(folder, "patch@patch_1.mp4").read_bytes(), b"orig-patch-1")

        reloaded = store.load_manifest(folder)
        self.assertEqual([e["created"] for e in reloaded["segments"]], [shared_ts, shared_ts])
        self.assertEqual(reloaded["bridges"][0]["created"], shared_ts)
        self.assertEqual(reloaded["layers"][0]["created"], shared_ts)
        self.assertEqual(reloaded["patches"][0]["created"], shared_ts)

    def test_checkpoint_restore_purges_all_cached_video_keys_from_manifest(self):
        folder = self._seq_folder("seq_vid_purge")
        t1 = _seg_entry(1, "a", "2026-11-29T11:00:01", seed=1)
        _write_take_files(folder, t1, b"v1")
        store.write_manifest(folder, {"version": 1, "name": "seq_vid_purge", "segments": [t1], "takes": []})

        tl1 = document([box("a", 22, prompt="V1", seed=1)])
        project_store.save_current("proj-vid-purge", title="Vid Purge", sequence="seq_vid_purge", timeline=tl1)
        cp1 = project_store.save_checkpoint("proj-vid-purge", "Cut 1", timeline=tl1, sequence="seq_vid_purge")

        # Archive t1, replace with t2, and populate every cached video key in manifest.json.
        now = datetime.datetime(2026, 11, 29, 11, 5, 0)
        rel_t1 = store.move_take(folder, t1["stem"], now)
        t2 = _seg_entry(1, "a", "2026-11-29T11:05:00", seed=2)
        _write_take_files(folder, t2, b"v2")
        cached_keys = (
            "full_video",
            "draft_video",
            "preview_video",
            "partial_video",
            "delivery_video",
            "track_full",
            "track_draft",
            "track_delivery",
        )
        manifest_with_caches = {
            "version": 1,
            "name": "seq_vid_purge",
            "segments": [t2],
            "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_t1}],
            **{k: {"file": f"{k}.mp4", "sources": "1"} for k in cached_keys},
        }
        store.write_manifest(folder, manifest_with_caches)

        project_store.restore_checkpoint("proj-vid-purge", cp1["id"])
        after = store.load_manifest(folder)
        for key in cached_keys:
            self.assertNotIn(key, after, f"restore_checkpoint must remove stale {key!r} cache key")

        # Also verify cached video keys are purged even when no takes are swapped.
        manifest_no_swap = store.load_manifest(folder)
        for key in cached_keys:
            manifest_no_swap[key] = {"file": f"{key}_2.mp4", "sources": "1"}
        store.write_manifest(folder, manifest_no_swap)

        project_store.restore_checkpoint("proj-vid-purge", cp1["id"])
        after_no_swap = store.load_manifest(folder)
        for key in cached_keys:
            self.assertNotIn(key, after_no_swap, f"restore_checkpoint must purge {key!r} even without take swaps")

    def test_delete_project_media_fail_closed_on_user_dir_and_workflow_scan_errors(self):
        # 1) folder_paths.get_user_directory() raising an error must preserve media on disk
        f_err = self._seq_folder("seq_fp_err")
        (Path(f_err) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-fp-err", title="FP Err", sequence="seq_fp_err", timeline=document([box("a", 22)]))
        with mock.patch.object(folder_paths, "get_user_directory", side_effect=RuntimeError("user dir error")):
            res_err = project_store.delete_project("p-fp-err", delete_media=True)
        self.assertTrue(res_err["ok"])
        self.assertFalse(res_err["media_deleted"])
        self.assertTrue(res_err.get("media_kept_reason"))
        self.assertIn("unreadable_native_workflow:", res_err["media_kept_reason"])
        self.assertTrue(os.path.isdir(f_err))
        self.assertIsNone(project_store.load_current("p-fp-err"))

        # 2) Empty user directory string must preserve media on disk
        f_empty = self._seq_folder("seq_fp_empty")
        (Path(f_empty) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-fp-empty", title="FP Empty", sequence="seq_fp_empty", timeline=document([box("a", 22)]))
        with mock.patch.object(folder_paths, "get_user_directory", return_value=""):
            res_empty = project_store.delete_project("p-fp-empty", delete_media=True)
        self.assertTrue(res_empty["ok"])
        self.assertFalse(res_empty["media_deleted"])
        self.assertTrue(res_empty.get("media_kept_reason"))
        self.assertTrue(os.path.isdir(f_empty))

        # 3) Missing user directory on disk must preserve media on disk
        f_missing = self._seq_folder("seq_fp_missing")
        (Path(f_missing) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-fp-missing", title="FP Missing", sequence="seq_fp_missing", timeline=document([box("a", 22)]))
        with mock.patch.object(folder_paths, "get_user_directory", return_value=str(self.root / "nonexistent_user_dir")):
            res_missing = project_store.delete_project("p-fp-missing", delete_media=True)
        self.assertTrue(res_missing["ok"])
        self.assertFalse(res_missing["media_deleted"])
        self.assertTrue(res_missing.get("media_kept_reason"))
        self.assertTrue(os.path.isdir(f_missing))

        # 4) Path.glob raising OSError must preserve media on disk
        f_glob = self._seq_folder("seq_glob_err")
        (Path(f_glob) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-glob-err", title="Glob Err", sequence="seq_glob_err", timeline=document([box("a", 22)]))
        with mock.patch.object(Path, "glob", side_effect=OSError("permission denied")):
            res_glob = project_store.delete_project("p-glob-err", delete_media=True)
        self.assertTrue(res_glob["ok"])
        self.assertFalse(res_glob["media_deleted"])
        self.assertTrue(res_glob.get("media_kept_reason"))
        self.assertTrue(os.path.isdir(f_glob))

        # 5) Path.is_file raising OSError during workflow scan must preserve media on disk
        wf_dir = self.user_dir / "default" / "workflows"
        wf_dir.mkdir(parents=True, exist_ok=True)
        wf_file = wf_dir / "check_err.json"
        wf_file.write_text("{}", encoding="utf-8")
        f_isfile = self._seq_folder("seq_isfile_err")
        (Path(f_isfile) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current("p-isfile-err", title="IsFile Err", sequence="seq_isfile_err", timeline=document([box("a", 22)]))
        orig_is_file = Path.is_file

        def _failing_is_file(self_path):
            if self_path.name == "check_err.json":
                raise OSError("stat failed")
            return orig_is_file(self_path)

        with mock.patch.object(Path, "is_file", _failing_is_file):
            res_isfile = project_store.delete_project("p-isfile-err", delete_media=True)
        self.assertTrue(res_isfile["ok"])
        self.assertFalse(res_isfile["media_deleted"])
        self.assertTrue(res_isfile.get("media_kept_reason"))
        self.assertTrue(os.path.isdir(f_isfile))

    def test_migrate_h3c_projects_defers_flag_and_cache_on_scandir_oserror_then_recovers(self):
        from h3_continuity import studio_db

        projects_root = self.system_dir / "h3c_projects"
        disk_proj_dir = projects_root / "disk-legacy-1"
        disk_proj_dir.mkdir(parents=True, exist_ok=True)
        (disk_proj_dir / "current.json").write_text(
            json.dumps({
                "id": "disk-legacy-1",
                "title": "Disk Legacy Project",
                "sequence": "seq_disk_legacy",
                "revision": 2,
                "timeline": document([box("a", 22, prompt="Recovered shot", seed=5)]),
                "created": 1700000001.0,
                "updated": 1700000010.0,
            }),
            encoding="utf-8",
        )

        target = studio_db.db_path()
        real_path = studio_db._canonical_path(target)
        studio_db._SCHEMA_READY.discard(real_path)
        studio_db._MIGRATED_PATHS.discard(real_path)

        orig_scandir = os.scandir

        def _failing_scandir(path="."):
            if os.path.normcase(os.path.realpath(str(path))) == os.path.normcase(os.path.realpath(str(projects_root))):
                raise OSError("transient scandir failure")
            return orig_scandir(path)

        with mock.patch("os.scandir", side_effect=_failing_scandir):
            with studio_db.connect(target) as db:
                flag = db.execute(
                    "SELECT value FROM studio_meta WHERE key = 'h3c_projects_migrated_v1'"
                ).fetchone()
                row = db.execute("SELECT id FROM projects WHERE id = 'disk-legacy-1'").fetchone()

        self.assertIsNone(flag)
        self.assertIsNone(row)
        self.assertNotIn(real_path, studio_db._MIGRATED_PATHS)

        # Subsequent connection after scandir recovers imports disk projects, sets the flag, and caches real_path.
        with studio_db.connect(target) as db:
            flag = db.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_projects_migrated_v1'"
            ).fetchone()
            row = db.execute("SELECT id, title FROM projects WHERE id = 'disk-legacy-1'").fetchone()

        self.assertIsNotNone(flag)
        self.assertEqual(flag["value"], "1")
        self.assertIsNotNone(row)
        self.assertEqual(row["title"], "Disk Legacy Project")
        self.assertIn(real_path, studio_db._MIGRATED_PATHS)

    def test_delete_project_media_quarantine_rename_failure_aborts_without_sqlite_delete(self):
        folder = self._seq_folder("seq_rename_fail")
        marker = Path(folder) / "seg_0001.mp4"
        marker.write_bytes(b"video")
        project_store.save_current(
            "p-rename-fail",
            title="Rename Fail",
            sequence="seq_rename_fail",
            timeline=document([box("a", 22)]),
        )

        with mock.patch("os.rename", side_effect=OSError("file in use")):
            with self.assertRaises(OSError):
                project_store.delete_project("p-rename-fail", delete_media=True)

        # SQLite project row and media folder remain intact.
        self.assertIsNotNone(project_store.load_current("p-rename-fail"))
        self.assertTrue(os.path.isdir(folder))
        self.assertEqual(marker.read_bytes(), b"video")

    def test_delete_project_media_quarantine_sqlite_failure_restores_folder(self):
        from h3_continuity import studio_db

        folder = self._seq_folder("seq_sqlite_fail")
        marker = Path(folder) / "seg_0001.mp4"
        marker.write_bytes(b"video")
        project_store.save_current(
            "p-sqlite-fail",
            title="SQLite Fail",
            sequence="seq_sqlite_fail",
            timeline=document([box("a", 22)]),
        )

        with mock.patch(
            "h3_continuity.studio_db.fts_delete_in_tx",
            side_effect=sqlite3.OperationalError("simulated sqlite failure"),
        ):
            with self.assertRaises((studio_db.StudioStorageError, sqlite3.Error)):
                project_store.delete_project("p-sqlite-fail", delete_media=True)

        # Staged folder was restored back to original path and SQLite row remains intact.
        self.assertIsNotNone(project_store.load_current("p-sqlite-fail"))
        self.assertTrue(os.path.isdir(folder))
        self.assertEqual(marker.read_bytes(), b"video")
        leftovers = [p for p in self.sequences_dir.iterdir() if p.name.startswith(".deleting_")]
        self.assertEqual(leftovers, [])

    def test_deleting_staging_folders_ignored_in_scans_and_cleaned_up(self):
        from h3_continuity import studio_db

        active_folder = self._seq_folder("seq_active_scan")
        confirmed_folder = self.sequences_dir / ".deleting_seq_old_deadbeef1234"
        confirmed_folder.mkdir(parents=True, exist_ok=True)
        (confirmed_folder / "seg_0001.mp4").write_bytes(b"stale")

        # Unconfirmed folder whose project is still alive and whose original folder is missing -> restored.
        project_store.save_current(
            "p-unconfirmed-live",
            title="Live Unconfirmed",
            sequence="seq_unconfirmed_live",
            timeline=document([box("a", 22)]),
        )
        unconfirmed_live = self.sequences_dir / ".deleting_seq_unconfirmed_live_abcdef123456"
        unconfirmed_live.mkdir(parents=True, exist_ok=True)
        (unconfirmed_live / "seg_0001.mp4").write_bytes(b"precious")

        # Unconfirmed folder with no live project reference -> preserved (never blindly deleted).
        unconfirmed_orphan = self.sequences_dir / ".deleting_seq_unconfirmed_orphan_123456abcdef"
        unconfirmed_orphan.mkdir(parents=True, exist_ok=True)
        (unconfirmed_orphan / "seg_0001.mp4").write_bytes(b"keep-me")

        with studio_db.transaction() as db:
            db.execute(
                "INSERT INTO pending_media_deletes (staged_name, sequence, created) VALUES (?, ?, ?)",
                (confirmed_folder.name, "seq_old", time.time()),
            )

        used = project_store._all_used_sequences()
        self.assertIn(os.path.normcase("seq_active_scan"), used)
        self.assertNotIn(os.path.normcase(confirmed_folder.name), used)

        removed = project_store.cleanup_stale_deleting_media()
        self.assertEqual(removed, 1)
        self.assertFalse(confirmed_folder.exists())
        self.assertTrue(os.path.isdir(active_folder))

        # Unconfirmed live folder was restored to its original sequence path.
        restored_path = self.sequences_dir / "seq_unconfirmed_live"
        self.assertTrue(restored_path.is_dir())
        self.assertEqual((restored_path / "seg_0001.mp4").read_bytes(), b"precious")
        self.assertFalse(unconfirmed_live.exists())

        # Unconfirmed orphan folder was preserved rather than deleted.
        self.assertTrue(unconfirmed_orphan.is_dir())
        self.assertEqual((unconfirmed_orphan / "seg_0001.mp4").read_bytes(), b"keep-me")

        # Confirmed row was cleared from pending_media_deletes.
        with studio_db.connect() as db:
            row = db.execute(
                "SELECT staged_name FROM pending_media_deletes WHERE staged_name = ?",
                (confirmed_folder.name,),
            ).fetchone()
        self.assertIsNone(row)

    def test_delete_project_rollback_retries_and_preserves_on_failed_restore(self):
        from h3_continuity import studio_db

        # 1) Transient PermissionError during rollback succeeds on retry.
        folder_retry = self._seq_folder("seq_rollback_retry")
        (Path(folder_retry) / "seg_0001.mp4").write_bytes(b"retry-video")
        project_store.save_current(
            "p-rollback-retry",
            title="Rollback Retry",
            sequence="seq_rollback_retry",
            timeline=document([box("a", 22)]),
        )
        real_rename = os.rename
        restore_calls = {"n": 0}

        def _flaky_rename(src, dst):
            if os.path.basename(src).startswith(".deleting_"):
                restore_calls["n"] += 1
                if restore_calls["n"] == 1:
                    raise PermissionError("transient lock")
            return real_rename(src, dst)

        with (
            mock.patch("os.rename", side_effect=_flaky_rename),
            mock.patch("time.sleep", return_value=None),
            mock.patch(
                "h3_continuity.studio_db.fts_delete_in_tx",
                side_effect=sqlite3.OperationalError("simulated sqlite failure"),
            ),
        ):
            with self.assertRaises((studio_db.StudioStorageError, sqlite3.Error)):
                project_store.delete_project("p-rollback-retry", delete_media=True)

        self.assertEqual(restore_calls["n"], 2)
        self.assertTrue(os.path.isdir(folder_retry))
        self.assertEqual((Path(folder_retry) / "seg_0001.mp4").read_bytes(), b"retry-video")

        # 2) Persistent PermissionError keeps folder tracked and unconfirmed so cleanup never deletes it.
        folder_stuck = self._seq_folder("seq_rollback_stuck")
        (Path(folder_stuck) / "seg_0001.mp4").write_bytes(b"stuck-video")
        project_store.save_current(
            "p-rollback-stuck",
            title="Rollback Stuck",
            sequence="seq_rollback_stuck",
            timeline=document([box("a", 22)]),
        )

        def _fail_restore_rename(src, dst):
            if os.path.basename(src).startswith(".deleting_"):
                raise PermissionError("persistent lock")
            return real_rename(src, dst)

        try:
            with (
                mock.patch("os.rename", side_effect=_fail_restore_rename),
                mock.patch("time.sleep", return_value=None),
                mock.patch(
                    "h3_continuity.studio_db.fts_delete_in_tx",
                    side_effect=sqlite3.OperationalError("simulated sqlite failure"),
                ),
            ):
                with self.assertRaises((studio_db.StudioStorageError, sqlite3.Error)):
                    project_store.delete_project("p-rollback-stuck", delete_media=True)

            stuck_dirs = [
                p for p in self.sequences_dir.iterdir() if p.name.startswith(".deleting_seq_rollback_stuck_")
            ]
            self.assertEqual(len(stuck_dirs), 1)
            stuck_norm = project_store._normalize_staged_path(str(stuck_dirs[0]))
            self.assertIn(stuck_norm, project_store._ACTIVE_STAGED_DELETES)
            # Cleanup must not delete the unconfirmed, tracked folder.
            self.assertEqual(project_store.cleanup_stale_deleting_media(), 0)
            self.assertTrue(stuck_dirs[0].is_dir())
        finally:
            with project_store.LOCK:
                project_store._ACTIVE_STAGED_DELETES.clear()

    def test_cleanup_stale_deleting_media_skips_nested_symlink(self):
        from h3_continuity import studio_db

        outside_dir = self.root / "outside_target"
        outside_dir.mkdir(parents=True, exist_ok=True)
        outside_file = outside_dir / "keep.txt"
        outside_file.write_text("safe", encoding="utf-8")

        staged = self.sequences_dir / ".deleting_seq_symlink_aabbccddeeff"
        staged.mkdir(parents=True, exist_ok=True)
        nested_link = staged / "escape"
        try:
            os.symlink(str(outside_dir), str(nested_link), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable in this environment")

        with studio_db.transaction() as db:
            db.execute(
                "INSERT INTO pending_media_deletes (staged_name, sequence, created) VALUES (?, ?, ?)",
                (staged.name, "seq_symlink", time.time()),
            )

        removed = project_store.cleanup_stale_deleting_media()
        self.assertEqual(removed, 0)
        self.assertTrue(staged.is_dir())
        self.assertTrue(outside_file.is_file())
        self.assertEqual(outside_file.read_text(encoding="utf-8"), "safe")

    def test_delete_project_releases_locks_before_rmtree(self):
        folder = self._seq_folder("seq_unlocked_rmtree")
        (Path(folder) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current(
            "p-unlocked-rmtree",
            title="Unlocked Rmtree",
            sequence="seq_unlocked_rmtree",
            timeline=document([box("a", 22)]),
        )

        real_rmtree = shutil.rmtree
        lock_acquired_during_rmtree = {"seq_lock": False, "store_lock": False}

        def _checking_rmtree(path, *args, **kwargs):
            def _probe():
                with nodes.sequence_lock(folder):
                    lock_acquired_during_rmtree["seq_lock"] = True
                    acquired = project_store.LOCK.acquire(timeout=1.0)
                    if acquired:
                        lock_acquired_during_rmtree["store_lock"] = True
                        project_store.LOCK.release()

            t = threading.Thread(target=_probe, daemon=True)
            t.start()
            t.join(timeout=2.0)
            return real_rmtree(path, *args, **kwargs)

        with mock.patch("shutil.rmtree", side_effect=_checking_rmtree):
            res = project_store.delete_project("p-unlocked-rmtree", delete_media=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["media_deleted"])
        self.assertTrue(lock_acquired_during_rmtree["seq_lock"])
        self.assertTrue(lock_acquired_during_rmtree["store_lock"])

    def test_cleanup_does_not_resurrect_concurrent_confirmed_delete_after_snapshot(self):
        from h3_continuity import studio_db

        folder = self._seq_folder("seq_toctou_race")
        (Path(folder) / "seg_0001.mp4").write_bytes(b"video")
        project_store.save_current(
            "p-toctou-race",
            title="TOCTOU Race",
            sequence="seq_toctou_race",
            timeline=document([box("a", 22)]),
        )

        real_scandir = os.scandir
        injected = {"done": False}
        staged_names: list[str] = []

        def _scandir_with_concurrent_delete(path):
            if not injected["done"] and os.path.normcase(os.path.realpath(path)) == os.path.normcase(
                os.path.realpath(str(self.sequences_dir))
            ):
                injected["done"] = True
                # Simulate a concurrent delete_project committing after cleanup's snapshot,
                # failing rmtree, and untracking the staged folder before scandir sees it.
                with (
                    mock.patch("shutil.rmtree", side_effect=OSError("locked file")),
                    mock.patch.object(project_store, "cleanup_stale_deleting_media", return_value=0),
                ):
                    project_store.delete_project("p-toctou-race", delete_media=True)
                staged_names.extend(
                    p.name for p in self.sequences_dir.iterdir() if p.name.startswith(".deleting_seq_toctou_race_")
                )
            return real_scandir(path)

        with mock.patch("os.scandir", side_effect=_scandir_with_concurrent_delete):
            removed = project_store.cleanup_stale_deleting_media()

        self.assertEqual(removed, 0)
        self.assertEqual(len(staged_names), 1)
        # Confirmed staged folder must NOT be resurrected back to seq_toctou_race.
        self.assertFalse(os.path.exists(folder))
        self.assertTrue((self.sequences_dir / staged_names[0]).is_dir())
        with studio_db.connect() as db:
            row = db.execute(
                "SELECT staged_name FROM pending_media_deletes WHERE staged_name = ?",
                (staged_names[0],),
            ).fetchone()
        self.assertIsNotNone(row)

        # A subsequent cleanup run sees the pending_media_deletes row and removes it cleanly.
        self.assertEqual(project_store.cleanup_stale_deleting_media(), 1)
        self.assertFalse((self.sequences_dir / staged_names[0]).exists())

    def test_list_checkpoints_uses_scalar_box_count_without_reading_timeline_json(self):
        from h3_continuity import studio_db

        pid = "proj-cp-box-count"
        seq = "seq_cp_box_count"
        tl_three = document([box("b1", 22, prompt="One"), box("b2", 22, prompt="Two"), box("b3", 22, prompt="Three")])
        tl_empty = document([])
        project_store.save_current(pid, title="Box Count Check", sequence=seq, timeline=tl_three)

        cp_three = project_store.save_checkpoint(pid, "Three Boxes", timeline=tl_three, sequence=seq)
        cp_empty = project_store.save_checkpoint(pid, "Empty Boxes", timeline=tl_empty, sequence=seq, kind="auto")

        with studio_db.transaction() as db:
            # Verify stored scalar box_count on save_checkpoint rows.
            stored = {
                row["id"]: row["box_count"]
                for row in db.execute(
                    "SELECT id, box_count FROM project_checkpoints WHERE project_id = ?", (pid,)
                ).fetchall()
            }
            self.assertEqual(stored[cp_three["id"]], 3)
            self.assertEqual(stored[cp_empty["id"]], 0)

            # Seed a malformed timeline_json row and a divergent box_count row to prove
            # list_checkpoints reads box_count directly and never parses timeline_json.
            db.execute(
                """
                INSERT INTO project_checkpoints
                    (id, project_id, name, sequence, box_count, timeline_json, active_takes_json, created)
                VALUES
                    ('cp_malformed', ?, 'Malformed Row', ?, 0, '{corrupt json', 'not-json', 1.0),
                    ('cp_scalar', ?, 'Scalar Source', ?, 7, '{"version":1,"boxes":[]}', 'null', 2.0)
                """,
                (pid, seq, pid, seq),
            )

        traced_sql: list[str] = []
        json_loads_args: list[str] = []
        real_connect = studio_db.connect
        real_loads = project_store.json.loads

        from contextlib import contextmanager

        @contextmanager
        def _tracing_connect(*args, **kwargs):
            with real_connect(*args, **kwargs) as conn:
                conn.set_trace_callback(traced_sql.append)
                try:
                    yield conn
                finally:
                    conn.set_trace_callback(None)

        def _spy_loads(s, *args, **kwargs):
            json_loads_args.append(s)
            return real_loads(s, *args, **kwargs)

        with (
            mock.patch.object(studio_db, "connect", side_effect=_tracing_connect),
            mock.patch.object(project_store.json, "loads", side_effect=_spy_loads),
        ):
            listed = project_store.list_checkpoints(pid)

        self.assertEqual(len(listed), 4)
        self.assertTrue(traced_sql, "Expected SQL trace from list_checkpoints")
        for stmt in traced_sql:
            self.assertNotIn("timeline_json", stmt.lower())
        for arg in json_loads_args:
            self.assertNotIn("corrupt json", str(arg))
            self.assertNotIn('"boxes"', str(arg))

        by_id = {item["id"]: item for item in listed}
        self.assertEqual(
            set(by_id[cp_three["id"]].keys()),
            {"id", "project_id", "name", "kind", "created", "sequence", "active_takes", "boxes"},
        )
        self.assertEqual(by_id[cp_three["id"]]["kind"], "manual")
        self.assertEqual(by_id[cp_empty["id"]]["kind"], "auto")
        self.assertEqual(by_id["cp_scalar"]["kind"], "manual")
        self.assertEqual(by_id[cp_three["id"]]["boxes"], 3)
        self.assertEqual(by_id[cp_empty["id"]]["boxes"], 0)
        self.assertEqual(by_id["cp_scalar"]["boxes"], 7)
        self.assertIsNone(by_id["cp_scalar"]["active_takes"])
        self.assertEqual(by_id["cp_malformed"]["boxes"], 0)
        self.assertEqual(by_id["cp_malformed"]["active_takes"], {})

        # Ordering remains newest first (created DESC, id DESC).
        self.assertEqual([item["id"] for item in listed[-2:]], ["cp_scalar", "cp_malformed"])

        # Single-checkpoint reads still return the full timeline unchanged.
        full = project_store.get_checkpoint(pid, cp_three["id"])
        self.assertEqual(len(full["timeline"]["boxes"]), 3)


if __name__ == "__main__":
    unittest.main()
