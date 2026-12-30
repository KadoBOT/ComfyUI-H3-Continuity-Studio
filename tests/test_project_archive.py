"""Unit tests for self-contained `.h3c-archive.zip` project export and restore."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from h3_continuity import project_archive


class _FakeFolderPaths:
    def __init__(self, root: Path):
        self.root = root
        self.dirs = {
            "input": str(root / "input"),
            "output": str(root / "output"),
            "temp": str(root / "temp"),
        }
        for d in self.dirs.values():
            os.makedirs(d, exist_ok=True)

    def get_directory_by_type(self, folder_type: str) -> str | None:
        return self.dirs.get(folder_type)

    @staticmethod
    def is_within_directory(root: str, target: str) -> bool:
        real_root = os.path.realpath(root)
        real_target = os.path.realpath(target)
        try:
            return os.path.commonpath([real_root, real_target]) == real_root
        except ValueError:
            return False


class ProjectArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-archive-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fp = _FakeFolderPaths(self.root)
        self.seq_root = Path(self.fp.dirs["output"]) / "h3_sequences"
        self.seq_root.mkdir(parents=True, exist_ok=True)

    def _seed_sample_project(self, seq_name: str = "harbor_seq"):
        seq_dir = self.seq_root / seq_name
        seq_dir.mkdir(parents=True, exist_ok=True)

        # Active rendered take + imported video + manifest
        (seq_dir / "seg_0001.mp4").write_bytes(b"active-mp4-bytes-0001")
        (seq_dir / "seg_0001.safetensors").write_bytes(b"latent-bytes-0001")
        (seq_dir / "seg_0001_last.png").write_bytes(b"\x89PNG\r\n\x1a\nlastframe")
        (seq_dir / "seg_0002.mp4").write_bytes(b"imported-video-bytes-0002")

        # Archived take under takes/
        archived_dir = seq_dir / "takes" / "seg_0001_20261229-120000"
        archived_dir.mkdir(parents=True, exist_ok=True)
        (archived_dir / "seg_0001.mp4").write_bytes(b"archived-old-take-mp4")
        (archived_dir / "seg_0001.safetensors").write_bytes(b"archived-old-take-latent")

        # Ephemeral .latent_cache (must be excluded)
        cache_dir = seq_dir / ".latent_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "temp_cache.safetensors").write_bytes(b"ephemeral-cache-bytes")

        seq_manifest = {
            "version": 1,
            "name": seq_name,
            "segments": [
                {"index": 1, "stem": "seg_0001", "video": {"file": "seg_0001.mp4"}},
                {"index": 2, "stem": "seg_0002", "video": {"file": "seg_0002.mp4"}, "imported": True},
            ],
            "takes": [
                {"index": 1, "stem": "seg_0001", "folder": "takes/seg_0001_20261229-120000"},
            ],
        }
        (seq_dir / "manifest.json").write_text(json.dumps(seq_manifest, indent=2), encoding="utf-8")

        # External audio track
        audio_dir = Path(self.fp.dirs["input"]) / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        (audio_dir / "score.wav").write_bytes(b"RIFF-fake-wav-data")

        # External reference picture
        refs_dir = Path(self.fp.dirs["input"]) / "refs"
        refs_dir.mkdir(parents=True, exist_ok=True)
        (refs_dir / "hero.png").write_bytes(b"\x89PNG\r\n\x1a\nhero-ref")

        # External still guide in output/h3_previews
        previews_dir = Path(self.fp.dirs["output"]) / "h3_previews"
        previews_dir.mkdir(parents=True, exist_ok=True)
        (previews_dir / "import_still_01.png").write_bytes(b"\x89PNG\r\n\x1a\nstill-guide")

        # External scene map in input/h3c_scene_maps
        maps_dir = Path(self.fp.dirs["input"]) / "h3c_scene_maps"
        maps_dir.mkdir(parents=True, exist_ok=True)
        (maps_dir / "abc1234567890abcdef0.png").write_bytes(b"\x89PNG\r\n\x1a\nscene-map")

        timeline = {
            "version": 1,
            "story": {"title": "Harbor Dawn"},
            "boxes": [
                {
                    "id": "b1",
                    "frames": 22,
                    "prompt": "Dawn at the harbor",
                    "previews": [
                        {
                            "target": {"kind": "first"},
                            "frame": 0,
                            "guide": {"type": "output", "subfolder": "h3_previews", "filename": "import_still_01.png"},
                        }
                    ],
                },
                {
                    "id": "b2",
                    "frames": 22,
                    "prompt": "Imported clip",
                    "imported": True,
                    "thumb": {"type": "output", "subfolder": f"h3_sequences/{seq_name}", "filename": "seg_0001_last.png"},
                },
            ],
            "audio_clips": [
                {"slot": "audio4", "file": {"type": "input", "subfolder": "audio", "filename": "score.wav"}, "start": 0.0}
            ],
            "pictures": [
                {"slot": "image17", "file": {"type": "input", "subfolder": "refs", "filename": "hero.png"}},
                {
                    "slot": "image18",
                    "title": "Scene map",
                    "file": {"type": "input", "subfolder": "h3c_scene_maps", "filename": "abc1234567890abcdef0.png"},
                    "scene_map": {
                        "picture": {"type": "input", "subfolder": "refs", "filename": "hero.png"},
                    },
                },
            ],
            "bible": {
                "version": 1,
                "style": {"look": "clean daylight"},
                "entities": [{"id": "e1", "name": "Elena", "kind": "character", "pictures": ["image17"]}],
            },
        }
        payload = {
            "format": "h3c-project-json",
            "version": 1,
            "exported": "2026-12-29T12:00:00+00:00",
            "metadata": {
                "source_id": "proj-harbor",
                "title": "Harbor Dawn",
                "sequence": seq_name,
                "folder": "Client A",
                "revision": 4,
                "updated": 1767000000,
            },
            "story_settings": {"premise": "Dawn at the harbor", "model": "qwen"},
            "timeline": timeline,
            "bible": timeline["bible"],
        }
        return payload, seq_dir

    def test_export_excludes_latent_cache_and_toggles_archived_takes_and_compression(self):
        payload, seq_dir = self._seed_sample_project()
        zip_no_takes = self.root / "no_takes.h3c-archive.zip"
        zip_with_takes = self.root / "with_takes.h3c-archive.zip"

        manifest_no = project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(zip_no_takes),
            folder_paths_mod=self.fp,
            include_archived_takes=False,
        )
        manifest_yes = project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(zip_with_takes),
            folder_paths_mod=self.fp,
            include_archived_takes=True,
        )

        self.assertFalse(manifest_no["include_archived_takes"])
        self.assertTrue(manifest_yes["include_archived_takes"])

        with zipfile.ZipFile(zip_no_takes, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("archive_manifest.json", names)
            self.assertIn("project.json", names)
            self.assertIn("sequence/manifest.json", names)
            self.assertIn("sequence/seg_0001.mp4", names)
            self.assertIn("sequence/seg_0002.mp4", names)
            self.assertFalse(any(".latent_cache" in n for n in names))
            self.assertFalse(any(n.startswith("sequence/takes/") for n in names))
            # Active manifest in archive without takes has takes pruned
            seq_m = json.loads(zf.read("sequence/manifest.json").decode("utf-8"))
            self.assertEqual(len(seq_m["segments"]), 2)
            self.assertEqual(seq_m["takes"], [])
            # Verify compression policy: ZIP_STORED for .mp4/.png, ZIP_DEFLATED for JSON
            self.assertEqual(zf.getinfo("sequence/seg_0001.mp4").compress_type, zipfile.ZIP_STORED)
            self.assertEqual(zf.getinfo("sequence/seg_0001_last.png").compress_type, zipfile.ZIP_STORED)
            self.assertEqual(zf.getinfo("archive_manifest.json").compress_type, zipfile.ZIP_DEFLATED)
            self.assertEqual(zf.getinfo("project.json").compress_type, zipfile.ZIP_DEFLATED)
            self.assertEqual(zf.getinfo("sequence/manifest.json").compress_type, zipfile.ZIP_DEFLATED)

        with zipfile.ZipFile(zip_with_takes, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("sequence/takes/seg_0001_20261229-120000/seg_0001.mp4", names)
            self.assertIn("sequence/takes/seg_0001_20261229-120000/seg_0001.safetensors", names)
            self.assertFalse(any(".latent_cache" in n for n in names))
            self.assertEqual(len(manifest_yes["assets"]), 4)

    def test_round_trip_restore_alongside_original_rewrites_paths_and_avoids_collisions(self):
        payload, seq_dir = self._seed_sample_project("harbor_seq")
        archive_path = self.root / "harbor.h3c-archive.zip"
        project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(archive_path),
            folder_paths_mod=self.fp,
            include_archived_takes=True,
        )

        saved_rows = {}

        def _save_project(new_id, *, title, sequence, timeline, story_settings, folder):
            row = {
                "id": new_id,
                "title": title,
                "sequence": sequence,
                "timeline": timeline,
                "story_settings": story_settings,
                "folder": folder,
                "revision": 1,
            }
            saved_rows[new_id] = row
            return row

        result = project_archive.import_archive_from_path(
            str(archive_path),
            sequences_root=str(self.seq_root),
            folder_paths_mod=self.fp,
            allocate_sequence=lambda base: f"{base}_import_1",
            save_project=_save_project,
        )

        project = result["project"]
        self.assertEqual(project["sequence"], "harbor_seq_import_1")
        self.assertEqual(project["title"], "Harbor Dawn")
        self.assertEqual(project["folder"], "Client A")
        self.assertEqual(project["story_settings"]["premise"], "Dawn at the harbor")
        self.assertEqual(project["timeline"]["bible"]["entities"][0]["name"], "Elena")

        # Verify restored sequence folder and updated manifest.json["name"]
        restored_seq = self.seq_root / "harbor_seq_import_1"
        self.assertTrue((restored_seq / "seg_0001.mp4").is_file())
        self.assertTrue((restored_seq / "takes" / "seg_0001_20261229-120000" / "seg_0001.mp4").is_file())
        restored_manifest = json.loads((restored_seq / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(restored_manifest["name"], "harbor_seq_import_1")

        # Verify rewritten paths in timeline
        tl = project["timeline"]
        audio_desc = tl["audio_clips"][0]["file"]
        self.assertEqual(audio_desc["type"], "input")
        self.assertEqual(audio_desc["subfolder"], "h3c_imports/harbor_seq_import_1/audio")
        self.assertTrue(
            (Path(self.fp.dirs["input"]) / audio_desc["subfolder"] / audio_desc["filename"]).is_file()
        )

        pic_desc = tl["pictures"][0]["file"]
        self.assertEqual(pic_desc["subfolder"], "h3c_imports/harbor_seq_import_1/refs")
        self.assertTrue(
            (Path(self.fp.dirs["input"]) / pic_desc["subfolder"] / pic_desc["filename"]).is_file()
        )

        # Still guide stays inside output/h3_previews and scene map stays inside input/h3c_scene_maps
        guide_desc = tl["boxes"][0]["previews"][0]["guide"]
        self.assertEqual(guide_desc["type"], "output")
        self.assertEqual(guide_desc["subfolder"], "h3_previews")
        self.assertTrue(
            (Path(self.fp.dirs["output"]) / guide_desc["subfolder"] / guide_desc["filename"]).is_file()
        )

        map_desc = tl["pictures"][1]["file"]
        self.assertEqual(map_desc["type"], "input")
        self.assertEqual(map_desc["subfolder"], "h3c_scene_maps")
        self.assertTrue(
            (Path(self.fp.dirs["input"]) / map_desc["subfolder"] / map_desc["filename"]).is_file()
        )

        # Sequence-internal thumb descriptor was rewritten to new sequence name
        self.assertEqual(tl["boxes"][1]["thumb"]["subfolder"], "h3_sequences/harbor_seq_import_1")

    def test_round_trip_restore_on_clean_workspace(self):
        payload, seq_dir = self._seed_sample_project("harbor_seq")
        archive_path = self.root / "harbor.h3c-archive.zip"
        project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(archive_path),
            folder_paths_mod=self.fp,
            include_archived_takes=False,
        )

        clean_root = self.root / "clean_machine"
        clean_fp = _FakeFolderPaths(clean_root)
        clean_seq_root = Path(clean_fp.dirs["output"]) / "h3_sequences"
        clean_seq_root.mkdir(parents=True, exist_ok=True)

        result = project_archive.import_archive_from_path(
            str(archive_path),
            sequences_root=str(clean_seq_root),
            folder_paths_mod=clean_fp,
            allocate_sequence=lambda base: base,
            save_project=lambda new_id, **kw: {"id": new_id, **kw},
            folder="Restored",
        )
        self.assertEqual(result["project"]["sequence"], "harbor_seq")
        self.assertEqual(result["project"]["folder"], "Restored")
        self.assertTrue((clean_seq_root / "harbor_seq" / "seg_0001.mp4").is_file())
        self.assertFalse((clean_seq_root / "harbor_seq" / "takes").exists())
        self.assertTrue((Path(clean_fp.dirs["output"]) / "h3_previews" / "import_still_01.png").is_file())
        self.assertTrue((Path(clean_fp.dirs["input"]) / "h3c_scene_maps" / "abc1234567890abcdef0.png").is_file())

    def test_rejects_zip_slip_and_symlink_and_leaves_zero_files(self):
        # 1. Zip-slip entry
        slip_zip = self.root / "slip.zip"
        with zipfile.ZipFile(slip_zip, "w") as zf:
            zf.writestr("sequence/../../escape.txt", b"pwned")
            zf.writestr("archive_manifest.json", json.dumps({"format": "h3c-project-archive", "version": 1}))
            zf.writestr("project.json", json.dumps({"format": "h3c-project-json", "timeline": {}}))

        with self.assertRaises(ValueError):
            project_archive.import_archive_from_path(
                str(slip_zip),
                sequences_root=str(self.seq_root),
                folder_paths_mod=self.fp,
                allocate_sequence=lambda base: "should_not_exist",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )
        self.assertFalse((self.seq_root / "should_not_exist").exists())
        self.assertFalse((self.root / "escape.txt").exists())

        # 2. Symlink entry
        sym_zip = self.root / "symlink.zip"
        with zipfile.ZipFile(sym_zip, "w") as zf:
            zi = zipfile.ZipInfo("sequence/link.mp4")
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "/etc/passwd")
            zf.writestr("archive_manifest.json", json.dumps({"format": "h3c-project-archive", "version": 1}))
            zf.writestr("project.json", json.dumps({"format": "h3c-project-json", "timeline": {}}))

        with self.assertRaises(ValueError):
            project_archive.import_archive_from_path(
                str(sym_zip),
                sequences_root=str(self.seq_root),
                folder_paths_mod=self.fp,
                allocate_sequence=lambda base: "sym_seq",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )
        self.assertFalse((self.seq_root / "sym_seq").exists())

    def test_failed_save_rolls_back_sequence_and_assets_cleanly(self):
        payload, seq_dir = self._seed_sample_project("rollback_src")
        archive_path = self.root / "rollback.h3c-archive.zip"
        project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(archive_path),
            folder_paths_mod=self.fp,
            include_archived_takes=False,
        )

        clean_root = self.root / "rollback_target"
        clean_fp = _FakeFolderPaths(clean_root)
        clean_seq_root = Path(clean_fp.dirs["output"]) / "h3_sequences"
        clean_seq_root.mkdir(parents=True, exist_ok=True)
        rolled_back_ids = []

        def _failing_save(new_id, **kw):
            raise RuntimeError("simulated sqlite failure")

        with self.assertRaises(RuntimeError):
            project_archive.import_archive_from_path(
                str(archive_path),
                sequences_root=str(clean_seq_root),
                folder_paths_mod=clean_fp,
                allocate_sequence=lambda base: "rollback_dst",
                save_project=_failing_save,
                rollback_project=lambda pid: rolled_back_ids.append(pid),
            )

        self.assertEqual(len(rolled_back_ids), 1)
        self.assertFalse((clean_seq_root / "rollback_dst").exists())
        self.assertFalse((Path(clean_fp.dirs["input"]) / "h3c_imports" / "rollback_dst").exists())
        self.assertFalse((Path(clean_fp.dirs["output"]) / "h3_previews" / "import_still_01.png").exists())
        self.assertFalse((Path(clean_fp.dirs["input"]) / "h3c_scene_maps" / "abc1234567890abcdef0.png").exists())

    def test_checksum_mismatch_rejects_and_rolls_back(self):
        bad_zip = self.root / "bad_hash.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("sequence/seg_0001.mp4", b"tampered-bytes")
            zf.writestr(
                "archive_manifest.json",
                json.dumps(
                    {
                        "format": "h3c-project-archive",
                        "version": 1,
                        "sequence_files": [
                            {
                                "archive_path": "sequence/seg_0001.mp4",
                                "relative_path": "seg_0001.mp4",
                                "sha256": hashlib.sha256(b"original-bytes").hexdigest(),
                            }
                        ],
                        "assets": [],
                    }
                ),
            )
            zf.writestr("project.json", json.dumps({"format": "h3c-project-json", "timeline": {}}))

        with self.assertRaises(ValueError):
            project_archive.import_archive_from_path(
                str(bad_zip),
                sequences_root=str(self.seq_root),
                folder_paths_mod=self.fp,
                allocate_sequence=lambda base: "tampered_seq",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )
        self.assertFalse((self.seq_root / "tampered_seq").exists())


if __name__ == "__main__":
    unittest.main()
