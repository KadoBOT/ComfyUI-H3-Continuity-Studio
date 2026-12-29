"""Backend tests for starting a new take (clear/vacate) and deleting the current take."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import nodes, project_store, routes, store, takes, timeline as rules, timing
from .helpers import box, document

KNOWN = dict(width=64, height=64, context_frames=39, carry_audio=True, ref_image_size="match",
             audio_context_frames=0)


class TakeClearAndDeleteCurrentTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-take-clear-")
        self.seq = "seq_clear_test"
        self.folder = os.path.join(self.root, self.seq)
        os.makedirs(self.folder, exist_ok=True)
        self.line = document([box("a", 107, seed=42), box("b", 107, cut=True, seed=99)])
        self.parsed = rules.parse(json.dumps(self.line))
        self.manifest = store.empty_manifest(self.seq)
        self.manifest["full_video"] = {"file": "full.mp4"}
        self.manifest["preview_video"] = {"file": "preview.mp4"}
        self.manifest["partial_video"] = {"file": "partial.mp4"}
        self.manifest["draft_video"] = {"file": "draft.mp4"}
        for idx, item in enumerate(self.line["boxes"]):
            entry = self._make_entry(idx, item["id"], item["seed"], f"2026-12-05T10:0{idx}:00")
            self.manifest["segments"].append(entry)
            self._write_entry(entry)
        store.write_manifest(self.folder, self.manifest)
        self._patch_root = mock.patch.object(nodes, "sequences_root", return_value=self.root)
        self._patch_root.start()

    def tearDown(self):
        self._patch_root.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_entry(self, index, box_id, seed, created, stem=None):
        layout = rules.layout_key(self.parsed, index, KNOWN["context_frames"])
        settings = rules.box_settings(
            rules.is_fresh(self.parsed, index),
            rules.box_slots(self.parsed, index, KNOWN["context_frames"]).mode,
            KNOWN["width"], KNOWN["height"], KNOWN["context_frames"],
            KNOWN["carry_audio"], KNOWN["ref_image_size"],
            audio_context_frames=KNOWN["audio_context_frames"],
        )
        stem = stem or store.stem(index + 1)
        return {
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

    def _write_entry(self, entry):
        store.save_segment(
            self.folder, entry,
            torch.zeros(1, 24, timing.tokens_for_frames(entry["frames"]), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(entry["frames"])),
            None,
        )
        with open(os.path.join(self.folder, entry["video"]["file"]), "wb") as handle:
            handle.write(b"fake-mp4-data")

    def _body(self, **extra):
        return {"name": self.seq, "timeline": json.dumps(self.line), "settings": KNOWN, **extra}

    def test_clear_archives_active_take_and_blocks_follow_resurrection(self):
        res = takes.clear(self._body(box="a"))
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["archived"])
        self.assertTrue(res["folder"].startswith("takes/"))

        manifest = store.load_manifest(self.folder)
        self.assertEqual([store.box_of(seg) for seg in manifest["segments"]], ["b"])
        self.assertIn("a", manifest.get("vacated", []))
        for key in ("full_video", "draft_video", "preview_video", "partial_video"):
            self.assertNotIn(key, manifest)

        # Archived take stays listed and usable in Takes.
        listed = takes.listing(self._body(box="a"))
        self.assertTrue(listed["ok"])
        self.assertIsNone(listed["box"]["in_use"])
        self.assertEqual(len(listed["box"]["takes"]), 1)
        self.assertTrue(listed["box"]["takes"][0]["usable"])

        # Follow on next status poll MUST NOT put the archived take back.
        status_res = takes.status(self._body(follow=True))
        self.assertTrue(status_res["ok"])
        self.assertFalse(status_res.get("followed"))
        self.assertEqual([store.box_of(seg) for seg in store.load_manifest(self.folder)["segments"]], ["b"])

    def test_use_and_save_automatically_clear_vacated_marker(self):
        cleared = takes.clear(self._body(box="a"))
        self.assertTrue(cleared["ok"])
        self.assertIn("a", store.load_manifest(self.folder).get("vacated", []))

        # Restoring via Use removes box from vacated.
        used = takes.use(self._body(box="a", take=cleared["folder"], created="2026-12-05T10:00:00"))
        self.assertTrue(used["ok"], used)
        manifest = store.load_manifest(self.folder)
        self.assertNotIn("vacated", manifest)
        self.assertEqual(store.box_of(manifest["segments"][0]), "a")

        # Clearing again and writing a new segment via store.write_manifest also drops vacated.
        self.assertTrue(takes.clear(self._body(box="a"))["ok"])
        manifest = store.load_manifest(self.folder)
        self.assertIn("a", manifest.get("vacated", []))
        fresh = self._make_entry(0, "a", 42, "2026-12-05T11:00:00", stem="seg_0001-2")
        self._write_entry(fresh)
        manifest["segments"].insert(0, fresh)
        store.write_manifest(self.folder, manifest)
        self.assertNotIn("vacated", store.load_manifest(self.folder))

    def test_delete_current_dry_run_and_apply_removes_files_and_prevents_resurrection(self):
        # First archive an older same-seed take in takes/ to verify delete-current also blocks follow resurrection.
        first_clear = takes.clear(self._body(box="a"))
        self.assertTrue(first_clear["ok"])
        second = self._make_entry(0, "a", 42, "2026-12-05T10:30:00", stem="seg_0001-2")
        self._write_entry(second)
        manifest = store.load_manifest(self.folder)
        manifest["segments"].insert(0, second)
        store.write_manifest(self.folder, manifest)

        dry = takes.delete(self._body(scope="current", box="a", apply=False))
        self.assertTrue(dry["ok"], dry)
        self.assertEqual(dry["count"], 1)
        self.assertGreater(dry["bytes"], 0)
        self.assertEqual(dry["protected_by_checkpoints"], 0)
        self.assertTrue(os.path.exists(os.path.join(self.folder, "seg_0001-2.safetensors")))

        applied = takes.delete(self._body(scope="current", box="a", apply=True))
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["count"], 1)
        self.assertEqual(applied["bytes"], dry["bytes"])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "seg_0001-2.safetensors")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "seg_0001-2.mp4")))

        manifest_after = store.load_manifest(self.folder)
        self.assertEqual([store.box_of(seg) for seg in manifest_after["segments"]], ["b"])
        self.assertIn("a", manifest_after.get("vacated", []))

        # Older same-seed archived take must NOT be resurrected by status(follow=True).
        status_res = takes.status(self._body(follow=True))
        self.assertTrue(status_res["ok"])
        self.assertFalse(status_res.get("followed"))
        self.assertEqual([store.box_of(seg) for seg in store.load_manifest(self.folder)["segments"]], ["b"])

    def test_delete_current_respects_checkpoint_and_timeline_protection(self):
        with mock.patch.object(project_store, "referenced_takes", return_value={"2026-12-05T10:00:00"}):
            res = takes.delete(self._body(scope="current", box="a", apply=True))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["count"], 0)
        self.assertEqual(res["protected_by_checkpoints"], 1)
        self.assertTrue(os.path.exists(os.path.join(self.folder, "seg_0001.safetensors")))

        # Also protected when referenced by another clip's source_take in the posted timeline.
        line_with_ref = document([
            box("a", 107, seed=42),
            box("b", 107, cut=True, seed=99, source_take="2026-12-05T10:00:00"),
        ])
        res2 = takes.delete({
            "name": self.seq,
            "timeline": json.dumps(line_with_ref),
            "settings": KNOWN,
            "scope": "current",
            "box": "a",
            "apply": True,
        })
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(res2["count"], 0)
        self.assertEqual(res2["protected_by_checkpoints"], 1)
        self.assertTrue(os.path.exists(os.path.join(self.folder, "seg_0001.safetensors")))

    def test_clear_and_delete_current_reject_when_sequence_busy(self):
        with mock.patch.object(takes, "busy", return_value=True):
            res_clear = takes.clear(self._body(box="a"))
            res_del = takes.delete(self._body(scope="current", box="a", apply=True))
        self.assertEqual(res_clear, {"ok": False, "error": takes.BUSY})
        self.assertEqual(res_del, {"ok": False, "error": takes.BUSY})

    def test_delete_current_rolls_back_if_file_is_locked(self):
        orig_move = shutil.move
        orig_remove = os.remove
        calls = {"n": 0}

        def fail_on_second_move(src, dst, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise PermissionError("file in use")
            return orig_move(src, dst, *args, **kwargs)

        def fail_on_second_remove(path, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise PermissionError("file in use")
            return orig_remove(path, *args, **kwargs)

        with mock.patch.object(shutil, "move", side_effect=fail_on_second_move), \
                mock.patch.object(os, "remove", side_effect=fail_on_second_remove):
            res = takes.delete(self._body(scope="current", box="a", apply=True))

        self.assertFalse(res["ok"])
        self.assertTrue(os.path.exists(os.path.join(self.folder, "seg_0001.safetensors")))
        self.assertTrue(os.path.exists(os.path.join(self.folder, "seg_0001.mp4")))
        self.assertEqual([store.box_of(seg) for seg in store.load_manifest(self.folder)["segments"]], ["a", "b"])

    def test_route_constant_and_handler_exist(self):
        self.assertEqual(routes.CLEAR_TAKE_ROUTE, "/h3c/timeline/takes/clear")
        self.assertTrue(callable(routes.timeline_clear_take))

    def _archive_take(self, folder_name, entry, extra_bytes=b"fake-video"):
        rel = f"takes/{folder_name}"
        target_dir = os.path.join(self.folder, rel)
        os.makedirs(target_dir, exist_ok=True)
        store.save_segment(
            target_dir,
            entry,
            torch.zeros(1, 24, timing.tokens_for_frames(entry.get("frames", 107)), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(entry.get("frames", 107))),
            None,
        )
        video_file = (entry.get("video") or {}).get("file") or f"{entry['stem']}.mp4"
        with open(os.path.join(target_dir, video_file), "wb") as handle:
            handle.write(extra_bytes)
        manifest = store.load_manifest(self.folder)
        manifest.setdefault("takes", []).append({"folder": rel, "entry": entry})
        store.write_manifest(self.folder, manifest)
        return rel

    def test_delete_unused_dry_run_and_apply_across_kinds_with_protections(self):
        # Create archived takes across box, bridge, layer, and patch kinds.
        box_take = self._make_entry(0, "a", 101, "2026-12-05T09:01:00", stem="seg_0001")
        box_protected = self._make_entry(0, "a", 102, "2026-12-05T09:02:00", stem="seg_0001")
        box_split_ref = self._make_entry(1, "b", 103, "2026-12-05T09:03:00", stem="seg_0002")
        bridge_take = {
            "stem": "bridge_b",
            "frames": 22,
            "video": {"file": "bridge_b.mp4"},
            "created": "2026-12-05T09:04:00",
            "timeline": {"bridge": "b", "seed": 201},
        }
        layer_take = {
            "stem": "layer_l1",
            "frames": 22,
            "video": {"file": "layer_l1.mp4"},
            "created": "2026-12-05T09:05:00",
            "timeline": {"layer": "l1", "seed": 202},
        }
        patch_take = {
            "stem": "patch_p1",
            "frames": 22,
            "patch": "p1",
            "video": {"file": "patch_p1.mp4"},
            "created": "2026-12-05T09:06:00",
            "timeline": {"patch": "p1", "seed": 203},
        }

        rel_box = self._archive_take("box_old", box_take, b"a" * 512)
        rel_protected = self._archive_take("box_ckpt", box_protected, b"b" * 512)
        rel_split = self._archive_take("box_split", box_split_ref, b"c" * 512)
        rel_bridge = self._archive_take("bridge_old", bridge_take, b"d" * 512)
        rel_layer = self._archive_take("layer_old", layer_take, b"e" * 512)
        rel_patch = self._archive_take("patch_old", patch_take, b"f" * 512)

        line_with_split = document([
            box("a", 107, seed=42),
            box("b", 107, cut=True, seed=99, source_take="2026-12-05T09:03:00"),
        ])
        req = {
            "name": self.seq,
            "timeline": json.dumps(line_with_split),
            "settings": KNOWN,
            "scope": "unused",
        }

        with mock.patch.object(project_store, "referenced_takes", return_value={"2026-12-05T09:02:00"}):
            dry = takes.delete({**req, "apply": False})
        self.assertTrue(dry["ok"], dry)
        self.assertEqual(dry["count"], 4)
        self.assertGreater(dry["bytes"], 0)
        self.assertEqual(dry["protected_by_checkpoints"], 2)
        self.assertIn("Kept 2 takes", dry.get("protected_note", ""))
        # Dry run must not delete anything.
        for rel in (rel_box, rel_protected, rel_split, rel_bridge, rel_layer, rel_patch):
            self.assertTrue(os.path.isdir(os.path.join(self.folder, rel)))

        with mock.patch.object(project_store, "referenced_takes", return_value={"2026-12-05T09:02:00"}):
            applied = takes.delete({**req, "apply": True})
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["count"], 4)
        self.assertEqual(applied["bytes"], dry["bytes"])
        self.assertEqual(applied["protected_by_checkpoints"], 2)

        # Unprotected archived takes across all 4 kinds are removed.
        for rel in (rel_box, rel_bridge, rel_layer, rel_patch):
            self.assertFalse(os.path.exists(os.path.join(self.folder, rel)))
        # Protected takes remain on disk and in manifest["takes"].
        for rel in (rel_protected, rel_split):
            self.assertTrue(os.path.isdir(os.path.join(self.folder, rel)))
        # Active takes in sequence root and manifest["segments"] are untouched.
        self.assertTrue(os.path.exists(os.path.join(self.folder, "seg_0001.safetensors")))
        self.assertTrue(os.path.exists(os.path.join(self.folder, "seg_0002.safetensors")))
        manifest_after = store.load_manifest(self.folder)
        self.assertEqual([store.box_of(seg) for seg in manifest_after["segments"]], ["a", "b"])
        self.assertEqual({item["folder"] for item in manifest_after.get("takes", [])}, {rel_protected, rel_split})

        # Busy sequence rejects scope="unused".
        with mock.patch.object(takes, "busy", return_value=True):
            busy_res = takes.delete({**req, "apply": True})
        self.assertEqual(busy_res, {"ok": False, "error": takes.BUSY})

    def test_delete_unused_protects_audio_freeze_patch_duplicate_active_and_unreadable_takes(self):
        # 1) Referenced by audio_source_take, freeze.source_take, and patch.source_take
        audio_ref = self._make_entry(0, "a", 301, "2026-12-05T09:11:00", stem="seg_0001")
        freeze_ref = self._make_entry(0, "a", 302, "2026-12-05T09:12:00", stem="seg_0001")
        patch_ref = self._make_entry(1, "b", 303, "2026-12-05T09:13:00", stem="seg_0002")
        # 2) Duplicate active created (matches active seg_0001 created timestamp in setUp)
        dup_active = self._make_entry(0, "a", 42, "2026-12-05T10:00:00", stem="seg_0001")
        # 3) Missing / empty created metadata (must fail closed)
        missing_created = self._make_entry(0, "a", 304, "", stem="seg_0001")
        missing_created.pop("created", None)
        # 4) Unreadable metadata (entry=None via transient OSError during safe_open; must fail closed)
        locked_take = self._make_entry(0, "a", 305, "2026-12-05T09:15:00", stem="seg_0001")
        # 5) One genuinely unprotected unused take (should be deleted)
        deletable = self._make_entry(1, "b", 306, "2026-12-05T09:16:00", stem="seg_0002")

        rel_audio = self._archive_take("audio_ref", audio_ref, b"1" * 256)
        rel_freeze = self._archive_take("freeze_ref", freeze_ref, b"2" * 256)
        rel_patch = self._archive_take("patch_ref", patch_ref, b"3" * 256)
        rel_dup = self._archive_take("dup_active", dup_active, b"4" * 256)
        rel_missing = self._archive_take("missing_created", missing_created, b"5" * 256)
        rel_locked = self._archive_take("locked_take", locked_take, b"6" * 256)
        rel_deletable = self._archive_take("deletable", deletable, b"7" * 512)

        locked_latent = os.path.normcase(os.path.abspath(os.path.join(self.folder, rel_locked, "seg_0001.safetensors")))
        orig_safe_open = takes.safe_open
        fail_locked = {"active": True}

        def flaky_safe_open(path, *args, **kwargs):
            if fail_locked["active"] and os.path.normcase(os.path.abspath(path)) == locked_latent:
                raise PermissionError("transient file lock")
            return orig_safe_open(path, *args, **kwargs)

        line = document([
            box(
                "a",
                107,
                seed=42,
                audio_source_take="2026-12-05T09:11:00",
                freeze={"source_frame": 0, "source_take": "2026-12-05T09:12:00"},
            ),
            box(
                "b",
                107,
                cut=True,
                seed=99,
                patches=[
                    {
                        "id": "p1",
                        "kind": "take",
                        "in_frame": 0,
                        "out_frame": 22,
                        "source_take": "2026-12-05T09:13:00",
                    }
                ],
            ),
        ])
        req = {
            "name": self.seq,
            "timeline": json.dumps(line),
            "settings": KNOWN,
            "scope": "unused",
        }

        takes._ENTRY_CACHE.clear()
        with mock.patch.object(takes, "safe_open", side_effect=flaky_safe_open), \
                mock.patch.object(project_store, "referenced_takes", return_value=set()), \
                mock.patch("h3_continuity.library_service.invalidate_disk_bytes_cache") as mock_invalidate:
            dry = takes.delete({**req, "apply": False})
            self.assertTrue(dry["ok"], dry)
            self.assertEqual(dry["count"], 1)
            self.assertEqual(dry["protected_by_checkpoints"], 3)

            applied = takes.delete({**req, "apply": True})
            self.assertTrue(applied["ok"], applied)
            self.assertEqual(applied["count"], 1)
            self.assertEqual(applied["protected_by_checkpoints"], 3)
            mock_invalidate.assert_called_once_with(self.folder)

        # Only the genuinely unprotected unused take was removed.
        self.assertFalse(os.path.exists(os.path.join(self.folder, rel_deletable)))
        for rel in (rel_audio, rel_freeze, rel_patch, rel_dup, rel_missing, rel_locked):
            self.assertTrue(os.path.isdir(os.path.join(self.folder, rel)), f"Expected {rel} to be preserved")

        # Verify read_entry() did NOT cache None on transient OSError: once lock clears, it reads metadata.
        fail_locked["active"] = False
        recovered = takes.read_entry(locked_latent)
        self.assertIsInstance(recovered, dict)
        self.assertEqual(recovered.get("created"), "2026-12-05T09:15:00")


if __name__ == "__main__":
    unittest.main()
