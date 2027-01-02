"""Unit tests for self-contained `.h3c-archive.zip` project export and restore."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import importlib
import json
import os
import sqlite3
import stat
import struct
import sys
import tempfile
import threading
import types
import unittest
import zipfile
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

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


def _make_safetensors_bytes(
    entry: dict,
    *,
    tensor_payload: bytes = b"\x01\x02\x03\x04\x05\x06\x07\x08",
    extra_meta: dict | None = None,
) -> bytes:
    """Build a valid minimal `.safetensors` binary with `__metadata__.h3c` without torch or safetensors."""
    meta = dict(extra_meta or {})
    meta["h3c"] = json.dumps(entry, ensure_ascii=False)
    header = {
        "__metadata__": meta,
        "video": {
            "dtype": "U8",
            "shape": [len(tensor_payload)],
            "data_offsets": [0, len(tensor_payload)],
        },
    }
    header_bytes = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return struct.pack("<Q", len(header_bytes)) + header_bytes + tensor_payload


def _read_safetensors_parts(path: Path) -> tuple[dict, bytes]:
    raw = path.read_bytes()
    header_len = struct.unpack("<Q", raw[:8])[0]
    header = json.loads(raw[8 : 8 + header_len].decode("utf-8"))
    payload = raw[8 + header_len :]
    return header, payload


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

        # Ephemeral .latent_cache and .proxies (must be excluded)
        cache_dir = seq_dir / ".latent_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "temp_cache.safetensors").write_bytes(b"ephemeral-cache-bytes")
        proxy_dir = seq_dir / ".proxies" / "half"
        proxy_dir.mkdir(parents=True, exist_ok=True)
        (proxy_dir / "seg_0001_deadbeef.mp4").write_bytes(b"ephemeral-proxy-bytes")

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
            self.assertFalse(any(".proxies" in n for n in names))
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
            self.assertFalse(any(".proxies" in n for n in names))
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

        # Verify timeline descriptors reuse identical existing assets alongside original
        tl = project["timeline"]
        audio_desc = tl["audio_clips"][0]["file"]
        self.assertEqual(audio_desc["type"], "input")
        self.assertEqual(audio_desc["subfolder"], "audio")
        self.assertEqual(audio_desc["filename"], "score.wav")
        self.assertTrue(
            (Path(self.fp.dirs["input"]) / audio_desc["subfolder"] / audio_desc["filename"]).is_file()
        )

        pic_desc = tl["pictures"][0]["file"]
        self.assertEqual(pic_desc["subfolder"], "refs")
        self.assertEqual(pic_desc["filename"], "hero.png")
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
        proj_bytes = json.dumps({"format": "h3c-project-json", "timeline": {}}).encode("utf-8")
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("sequence/seg_0001.mp4", b"tampered-bytes")
            zf.writestr(
                "archive_manifest.json",
                json.dumps(
                    {
                        "format": "h3c-project-archive",
                        "version": 1,
                        "project_json": {
                            "archive_path": "project.json",
                            "size": len(proj_bytes),
                            "sha256": hashlib.sha256(proj_bytes).hexdigest(),
                        },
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
            zf.writestr("project.json", proj_bytes)

        with self.assertRaises(ValueError):
            project_archive.import_archive_from_path(
                str(bad_zip),
                sequences_root=str(self.seq_root),
                folder_paths_mod=self.fp,
                allocate_sequence=lambda base: "tampered_seq",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )
        self.assertFalse((self.seq_root / "tampered_seq").exists())

    def test_mid_asset_checksum_mismatch_unlinks_partial_file_and_cleans_dirs(self):
        clean_root = self.root / "mid_asset_rollback"
        clean_fp = _FakeFolderPaths(clean_root)
        clean_seq_root = Path(clean_fp.dirs["output"]) / "h3_sequences"
        clean_seq_root.mkdir(parents=True, exist_ok=True)

        # Pre-seed colliding different bytes so assets unpack into new h3c_imports/<seq>/... dirs
        (Path(clean_fp.dirs["input"]) / "audio").mkdir(parents=True, exist_ok=True)
        (Path(clean_fp.dirs["input"]) / "audio" / "first.wav").write_bytes(b"different-first")
        (Path(clean_fp.dirs["input"]) / "audio" / "second.wav").write_bytes(b"different-second")

        proj_bytes = json.dumps({"format": "h3c-project-json", "timeline": {}}).encode("utf-8")
        first_bytes = b"good-first-audio"
        second_bytes = b"tampered-second-audio"
        bad_zip = self.root / "mid_asset_bad.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("project.json", proj_bytes)
            zf.writestr("assets/asset_0001/first.wav", first_bytes)
            zf.writestr("assets/asset_0002/second.wav", second_bytes)
            zf.writestr(
                "archive_manifest.json",
                json.dumps(
                    {
                        "format": "h3c-project-archive",
                        "version": 1,
                        "project_json": {
                            "archive_path": "project.json",
                            "size": len(proj_bytes),
                            "sha256": hashlib.sha256(proj_bytes).hexdigest(),
                        },
                        "sequence_files": [],
                        "assets": [
                            {
                                "id": "asset_0001",
                                "archive_path": "assets/asset_0001/first.wav",
                                "type": "input",
                                "subfolder": "audio",
                                "filename": "first.wav",
                                "sha256": hashlib.sha256(first_bytes).hexdigest(),
                            },
                            {
                                "id": "asset_0002",
                                "archive_path": "assets/asset_0002/second.wav",
                                "type": "input",
                                "subfolder": "audio",
                                "filename": "second.wav",
                                "sha256": hashlib.sha256(b"expected-different-bytes").hexdigest(),
                            },
                        ],
                    }
                ),
            )

        with self.assertRaises(ValueError):
            project_archive.import_archive_from_path(
                str(bad_zip),
                sequences_root=str(clean_seq_root),
                folder_paths_mod=clean_fp,
                allocate_sequence=lambda base: "mid_fail_seq",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )
        # Neither asset file nor the h3c_imports/mid_fail_seq directory should remain.
        self.assertFalse((Path(clean_fp.dirs["input"]) / "h3c_imports" / "mid_fail_seq").exists())
        self.assertFalse((clean_seq_root / "mid_fail_seq").exists())

    def test_zip_bomb_entry_count_and_uncompressed_byte_caps(self):
        proj_bytes = json.dumps({"format": "h3c-project-json", "timeline": {}}).encode("utf-8")
        big_data = b"A" * 4096
        bomb_zip = self.root / "bomb.zip"
        with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("project.json", proj_bytes)
            zf.writestr("sequence/seg_0001.mp4", big_data)
            zf.writestr(
                "archive_manifest.json",
                json.dumps(
                    {
                        "format": "h3c-project-archive",
                        "version": 1,
                        "project_json": {
                            "archive_path": "project.json",
                            "size": len(proj_bytes),
                            "sha256": hashlib.sha256(proj_bytes).hexdigest(),
                        },
                        "sequence_files": [
                            {
                                "archive_path": "sequence/seg_0001.mp4",
                                "relative_path": "seg_0001.mp4",
                                "sha256": hashlib.sha256(big_data).hexdigest(),
                            }
                        ],
                        "assets": [],
                    }
                ),
            )

        with mock.patch.object(project_archive, "MAX_ARCHIVE_ENTRIES", 2):
            with self.assertRaisesRegex(ValueError, "maximum entry count"):
                project_archive.import_archive_from_path(
                    str(bomb_zip),
                    sequences_root=str(self.seq_root),
                    folder_paths_mod=self.fp,
                    allocate_sequence=lambda base: "bomb_entries",
                    save_project=lambda new_id, **kw: {"id": new_id, **kw},
                )

        with mock.patch.object(project_archive, "MAX_ARCHIVE_UNCOMPRESSED_BYTES", 2048):
            with self.assertRaisesRegex(ValueError, "maximum uncompressed size"):
                project_archive.import_archive_from_path(
                    str(bomb_zip),
                    sequences_root=str(self.seq_root),
                    folder_paths_mod=self.fp,
                    allocate_sequence=lambda base: "bomb_bytes",
                    save_project=lambda new_id, **kw: {"id": new_id, **kw},
                )

    def test_rejects_undeclared_members_missing_checksums_and_project_json_tamper(self):
        proj_bytes = json.dumps({"format": "h3c-project-json", "timeline": {}}).encode("utf-8")

        # 1. project.json SHA-256 mismatch
        z1 = self.root / "bad_proj_sha.zip"
        with zipfile.ZipFile(z1, "w") as zf:
            zf.writestr("project.json", proj_bytes)
            zf.writestr(
                "archive_manifest.json",
                json.dumps(
                    {
                        "format": "h3c-project-archive",
                        "version": 1,
                        "project_json": {
                            "archive_path": "project.json",
                            "size": len(proj_bytes),
                            "sha256": "0" * 64,
                        },
                        "sequence_files": [],
                        "assets": [],
                    }
                ),
            )
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            project_archive.import_archive_from_path(
                str(z1),
                sequences_root=str(self.seq_root),
                folder_paths_mod=self.fp,
                allocate_sequence=lambda base: "bad_proj",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )

        # 2. Undeclared sequence file
        z2 = self.root / "undeclared_seq.zip"
        with zipfile.ZipFile(z2, "w") as zf:
            zf.writestr("project.json", proj_bytes)
            zf.writestr("sequence/sneaky.mp4", b"sneaky")
            zf.writestr(
                "archive_manifest.json",
                json.dumps(
                    {
                        "format": "h3c-project-archive",
                        "version": 1,
                        "project_json": {
                            "archive_path": "project.json",
                            "size": len(proj_bytes),
                            "sha256": hashlib.sha256(proj_bytes).hexdigest(),
                        },
                        "sequence_files": [],
                        "assets": [],
                    }
                ),
            )
        with self.assertRaisesRegex(ValueError, "undeclared sequence entry"):
            project_archive.import_archive_from_path(
                str(z2),
                sequences_root=str(self.seq_root),
                folder_paths_mod=self.fp,
                allocate_sequence=lambda base: "undeclared_seq",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )

        # 3. Undeclared asset file
        z3 = self.root / "undeclared_asset.zip"
        with zipfile.ZipFile(z3, "w") as zf:
            zf.writestr("project.json", proj_bytes)
            zf.writestr("assets/asset_9999/sneaky.png", b"sneaky")
            zf.writestr(
                "archive_manifest.json",
                json.dumps(
                    {
                        "format": "h3c-project-archive",
                        "version": 1,
                        "project_json": {
                            "archive_path": "project.json",
                            "size": len(proj_bytes),
                            "sha256": hashlib.sha256(proj_bytes).hexdigest(),
                        },
                        "sequence_files": [],
                        "assets": [],
                    }
                ),
            )
        with self.assertRaisesRegex(ValueError, "undeclared asset entry"):
            project_archive.import_archive_from_path(
                str(z3),
                sequences_root=str(self.seq_root),
                folder_paths_mod=self.fp,
                allocate_sequence=lambda base: "undeclared_asset",
                save_project=lambda new_id, **kw: {"id": new_id, **kw},
            )

    def test_rejects_double_slash_colon_and_case_colliding_duplicates(self):
        proj_bytes = json.dumps({"format": "h3c-project-json", "timeline": {}}).encode("utf-8")
        manifest = {
            "format": "h3c-project-archive",
            "version": 1,
            "project_json": {
                "archive_path": "project.json",
                "size": len(proj_bytes),
                "sha256": hashlib.sha256(proj_bytes).hexdigest(),
            },
            "sequence_files": [],
            "assets": [],
        }

        for label, bad_names in [
            ("double_slash", ["sequence//seg_0001.mp4"]),
            ("ntfs_colon", ["sequence/seg_0001.mp4:stream"]),
            ("case_dup", ["sequence/Seg_0001.mp4", "sequence/seg_0001.mp4"]),
        ]:
            zpath = self.root / f"{label}.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("project.json", proj_bytes)
                zf.writestr("archive_manifest.json", json.dumps(manifest))
                for name in bad_names:
                    zf.writestr(name, b"x")
            with self.assertRaises(ValueError, msg=f"Expected rejection for {label}"):
                project_archive.import_archive_from_path(
                    str(zpath),
                    sequences_root=str(self.seq_root),
                    folder_paths_mod=self.fp,
                    allocate_sequence=lambda base: f"bad_{label}",
                    save_project=lambda new_id, **kw: {"id": new_id, **kw},
                )

    def test_rendered_take_layout_freshness_preserved_on_reuse_and_collision_remap(self):
        payload, seq_dir = self._seed_sample_project("fresh_seq")

        def _fake_layout_keys(tl_dict, index, context):
            digest = hashlib.sha256(
                json.dumps(
                    {
                        "box": tl_dict["boxes"][index]["id"],
                        "context": context,
                        "audio": tl_dict.get("audio_clips"),
                        "pictures": tl_dict.get("pictures"),
                    },
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()
            return (digest,)

        orig_layout_0 = _fake_layout_keys(payload["timeline"], 0, 39)[0]
        seq_manifest = json.loads((seq_dir / "manifest.json").read_text(encoding="utf-8"))
        seq_manifest["segments"][0]["timeline"] = {"box": "b1", "layout": orig_layout_0}
        seq_manifest["segments"][0]["settings"] = {"context_frames": 39}
        seq_manifest["takes"][0]["timeline"] = {"box": "b1", "layout": orig_layout_0}
        seq_manifest["takes"][0]["settings"] = {"context_frames": 39}
        (seq_dir / "manifest.json").write_text(json.dumps(seq_manifest, indent=2), encoding="utf-8")

        archive_path = self.root / "fresh.h3c-archive.zip"
        project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(archive_path),
            folder_paths_mod=self.fp,
            include_archived_takes=True,
        )

        # Case A: Clean target -> original asset paths reused -> layout hash matches directly.
        clean_root = self.root / "fresh_clean"
        clean_fp = _FakeFolderPaths(clean_root)
        clean_seq_root = Path(clean_fp.dirs["output"]) / "h3_sequences"
        clean_seq_root.mkdir(parents=True, exist_ok=True)
        res_clean = project_archive.import_archive_from_path(
            str(archive_path),
            sequences_root=str(clean_seq_root),
            folder_paths_mod=clean_fp,
            allocate_sequence=lambda base: base,
            save_project=lambda new_id, **kw: {"id": new_id, **kw},
            compute_layout_keys=_fake_layout_keys,
        )
        clean_manifest = json.loads((clean_seq_root / "fresh_seq" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(
            clean_manifest["segments"][0]["timeline"]["layout"],
            _fake_layout_keys(res_clean["project"]["timeline"], 0, 39)[0],
        )
        self.assertEqual(res_clean["project"]["timeline"]["audio_clips"][0]["file"]["subfolder"], "audio")

        # Case B: Colliding different bytes at input/audio/score.wav -> remapped to h3c_imports/...
        # and manifest.json layout hashes are updated to match the remapped timeline.
        collide_root = self.root / "fresh_collide"
        collide_fp = _FakeFolderPaths(collide_root)
        collide_seq_root = Path(collide_fp.dirs["output"]) / "h3_sequences"
        collide_seq_root.mkdir(parents=True, exist_ok=True)
        (Path(collide_fp.dirs["input"]) / "audio").mkdir(parents=True, exist_ok=True)
        (Path(collide_fp.dirs["input"]) / "audio" / "score.wav").write_bytes(b"other-project-audio")

        res_collide = project_archive.import_archive_from_path(
            str(archive_path),
            sequences_root=str(collide_seq_root),
            folder_paths_mod=collide_fp,
            allocate_sequence=lambda base: "fresh_seq_import_1",
            save_project=lambda new_id, **kw: {"id": new_id, **kw},
            compute_layout_keys=_fake_layout_keys,
        )
        remapped_tl = res_collide["project"]["timeline"]
        self.assertEqual(
            remapped_tl["audio_clips"][0]["file"]["subfolder"],
            "h3c_imports/fresh_seq_import_1/audio",
        )
        expected_new_layout = _fake_layout_keys(remapped_tl, 0, 39)[0]
        self.assertNotEqual(expected_new_layout, orig_layout_0)
        collide_manifest = json.loads(
            (collide_seq_root / "fresh_seq_import_1" / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(collide_manifest["segments"][0]["timeline"]["layout"], expected_new_layout)
        self.assertEqual(collide_manifest["takes"][0]["timeline"]["layout"], expected_new_layout)

    def test_default_layout_keys_and_layer_remapping_against_real_timeline(self):
        """Exercise _default_layout_keys_fn() and _remap_manifest_layouts() against real h3_continuity.timeline & layers."""
        submodules = (
            ("h3_continuity.atomic_io", "h3_continuity/atomic_io.py"),
            ("h3_continuity.timing", "h3_continuity/timing.py"),
            ("h3_continuity.tracks", "h3_continuity/tracks.py"),
            ("h3_continuity.audio_windows", "h3_continuity/audio_windows.py"),
            ("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py"),
            ("h3_continuity.delivery", "h3_continuity/delivery.py"),
            ("h3_continuity.timed_text", "h3_continuity/timed_text.py"),
            ("h3_continuity.layers", "h3_continuity/layers.py"),
            ("h3_continuity.patches", "h3_continuity/patches.py"),
            ("h3_continuity.prompt_spec", "h3_continuity/prompt_spec.py"),
            ("h3_continuity.scene_maps", "h3_continuity/scene_maps.py"),
            ("h3_continuity.still_scene", "h3_continuity/still_scene.py"),
            ("h3_continuity.dialogue", "h3_continuity/dialogue.py"),
            ("h3_continuity.timeline", "h3_continuity/timeline.py"),
        )
        touched = [
            "h3_continuity.store",
            "h3_continuity.reference_assets",
            *(name for name, _ in submodules),
        ]
        saved_modules = {k: sys.modules.get(k) for k in touched}
        pkg = sys.modules["h3_continuity"]
        missing = object()
        saved_pkg_attrs = {
            name.split(".", 1)[1]: getattr(pkg, name.split(".", 1)[1], missing)
            for name in touched
            if name.startswith("h3_continuity.")
        }
        try:
            stub_store = types.ModuleType("h3_continuity.store")
            stub_store.box_of = lambda entry: ((entry.get("timeline") or {}).get("box") if isinstance(entry, dict) else None)
            stub_store.validate_name = lambda name: name
            sys.modules["h3_continuity.store"] = stub_store
            pkg.store = stub_store

            stub_ref = types.ModuleType("h3_continuity.reference_assets")
            stub_ref.validate = lambda value: value
            stub_ref.native_prompt = lambda *a, **kw: ""
            sys.modules["h3_continuity.reference_assets"] = stub_ref
            pkg.reference_assets = stub_ref

            repo_root = Path(__file__).resolve().parent.parent
            for mod_name, rel_path in submodules:
                spec = importlib.util.spec_from_file_location(mod_name, repo_root / rel_path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                setattr(pkg, mod_name.split(".", 1)[1], mod)

            real_timeline = sys.modules["h3_continuity.timeline"]
            real_layers = sys.modules["h3_continuity.layers"]

            def _make_tl(audio_subfolder: str) -> dict:
                return {
                    "version": 1,
                    "requires": ["video-layers-1"],
                    "prompt": "shared prompt",
                    "boxes": [
                        {
                            "id": "b1",
                            "frames": 124,
                            "prompt": "shot 1",
                            "seed": 11,
                            "layers": [
                                {
                                    "id": "lyr1",
                                    "prompt": "alt angle",
                                    "seed": 22,
                                }
                            ],
                            "switch": {"fade": 0, "cuts": [{"at": 40, "to": "lyr1"}]},
                        },
                        {
                            "id": "b2",
                            "frames": 124,
                            "prompt": "shot 2",
                            "seed": 33,
                            "cut": True,
                        },
                    ],
                    "audio_clips": [
                        {
                            "slot": "audio1",
                            "file": {"type": "input", "subfolder": audio_subfolder, "filename": "score.wav"},
                            "start": 0,
                            "source_start": 0,
                            "duration": 5.0,
                        }
                    ],
                }

            old_tl = _make_tl("audio")
            new_tl = _make_tl("h3c_imports/seq_import_1/audio")

            # 1. _default_layout_keys_fn() must accept a dict and match real timeline.layout_keys()
            default_fn = project_archive._default_layout_keys_fn()
            self.assertIsNotNone(default_fn)
            parsed_old = real_timeline.parse(json.dumps(old_tl))
            parsed_new = real_timeline.parse(json.dumps(new_tl))
            self.assertEqual(default_fn(old_tl, 0, 39), tuple(real_timeline.layout_keys(parsed_old, 0, 39)))
            self.assertEqual(default_fn(new_tl, 0, 39), tuple(real_timeline.layout_keys(parsed_new, 0, 39)))
            self.assertNotEqual(default_fn(old_tl, 0, 39)[0], default_fn(new_tl, 0, 39)[0])

            # 2. _remap_manifest_layouts() with compute_layout_keys=None parses old_tl/new_tl once each
            #    and remaps segments, box takes, active layers, and archived layer takes (with distinct seed).
            old_box_0_key = real_timeline.layout_key(parsed_old, 0, 39)
            new_box_0_key = real_timeline.layout_key(parsed_new, 0, 39)
            old_lyr = parsed_old.layers["b1"][0]
            new_lyr = parsed_new.layers["b1"][0]
            old_lyr_key = real_layers.layer_key(parsed_old, 0, old_lyr, 39)
            new_lyr_key = real_layers.layer_key(parsed_new, 0, new_lyr, 39)
            old_lyr_take_key = real_layers.layer_key(parsed_old, 0, {**old_lyr, "seed": 999}, 39)
            new_lyr_take_key = real_layers.layer_key(parsed_new, 0, {**new_lyr, "seed": 999}, 39)
            self.assertNotEqual(old_lyr_key, new_lyr_key)
            self.assertNotEqual(old_lyr_take_key, new_lyr_take_key)

            seq_manifest = {
                "name": "seq_import_1",
                "segments": [
                    {
                        "segment": 1,
                        "timeline": {
                            "box": "b1",
                            "layout": old_box_0_key,
                            "settings": {"context_frames": 39},
                            "memories": [{"box": "b1", "layout": old_box_0_key}],
                        },
                    }
                ],
                "layers": [
                    {
                        "layer": "lyr1",
                        "timeline": {
                            "layer": "lyr1",
                            "box": "b1",
                            "layout": old_lyr_key,
                            "seed": 22,
                            "settings": {"context_frames": 39},
                        },
                    }
                ],
                "takes": [
                    {
                        "segment": 1,
                        "timeline": {
                            "box": "b1",
                            "layout": old_box_0_key,
                            "settings": {"context_frames": 39},
                        },
                    },
                    {
                        "layer": "lyr1",
                        "timeline": {
                            "layer": "lyr1",
                            "box": "b1",
                            "layout": old_lyr_take_key,
                            "seed": 999,
                            "settings": {"context_frames": 39},
                        },
                    },
                ],
            }

            orig_parse = real_timeline.parse
            parse_calls = 0

            def _counting_parse(text):
                nonlocal parse_calls
                parse_calls += 1
                return orig_parse(text)

            with mock.patch.object(real_timeline, "parse", side_effect=_counting_parse):
                changed = project_archive._remap_manifest_layouts(seq_manifest, old_tl, new_tl)

            self.assertTrue(changed)
            self.assertEqual(parse_calls, 2, "old_tl and new_tl should each be parsed once outside the loop")
            self.assertEqual(seq_manifest["segments"][0]["timeline"]["layout"], new_box_0_key)
            self.assertEqual(seq_manifest["segments"][0]["timeline"]["memories"][0]["layout"], new_box_0_key)
            self.assertEqual(seq_manifest["takes"][0]["timeline"]["layout"], new_box_0_key)
            self.assertEqual(seq_manifest["layers"][0]["timeline"]["layout"], new_lyr_key)
            self.assertEqual(seq_manifest["takes"][1]["timeline"]["layout"], new_lyr_take_key)

            # 3. Also verify _remap_manifest_layouts() rewrites restored takes/<folder>/*.safetensors
            #    headers (including historical box seed) against real h3_continuity.timeline.
            take_seq_dir = self.root / "real_tl_takes_seq"
            take_folder = take_seq_dir / "takes" / "seg_0001_20261229-120000"
            take_folder.mkdir(parents=True, exist_ok=True)
            old_box_alt_seed = project_archive._parsed_with_box_seed(real_timeline, parsed_old, 0, 555)
            new_box_alt_seed = project_archive._parsed_with_box_seed(real_timeline, parsed_new, 0, 555)
            old_alt_key = real_timeline.layout_key(old_box_alt_seed, 0, 39)
            new_alt_key = real_timeline.layout_key(new_box_alt_seed, 0, 39)
            self.assertNotEqual(old_alt_key, new_alt_key)
            st_payload = b"REAL-TIMELINE-TENSOR-BYTES"
            st_path = take_folder / "seg_0001.safetensors"
            st_path.write_bytes(
                _make_safetensors_bytes(
                    {
                        "index": 1,
                        "stem": "seg_0001",
                        "created": "2026-12-29T12:00:00Z",
                        "settings": {"context_frames": 39},
                        "timeline": {
                            "box": "b1",
                            "seed": 555,
                            "layout": old_alt_key,
                            "memories": [{"box": "b1", "layout": old_box_0_key}],
                        },
                    },
                    tensor_payload=st_payload,
                )
            )
            lightweight_manifest = {
                "name": "real_tl_takes_seq",
                "segments": [],
                "takes": [{"index": 1, "archived": "2026-12-29T12:00:00Z", "folder": "takes/seg_0001_20261229-120000"}],
            }
            changed_take = project_archive._remap_manifest_layouts(
                lightweight_manifest,
                old_tl,
                new_tl,
                seq_dir=str(take_seq_dir),
                folder_paths_mod=self.fp,
            )
            self.assertTrue(changed_take)
            st_header, st_bytes = _read_safetensors_parts(st_path)
            self.assertEqual(st_bytes, st_payload)
            st_entry = json.loads(st_header["__metadata__"]["h3c"])
            self.assertEqual(st_entry["timeline"]["layout"], new_alt_key)
            self.assertIn(st_entry["timeline"]["layout"], real_timeline.layout_keys(new_box_alt_seed, 0, 39))
            self.assertEqual(st_entry["timeline"]["memories"][0]["layout"], new_box_0_key)
        finally:
            for k, prev in saved_modules.items():
                if prev is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = prev
            for attr, prev in saved_pkg_attrs.items():
                if prev is missing:
                    if hasattr(pkg, attr):
                        delattr(pkg, attr)
                else:
                    setattr(pkg, attr, prev)

    def test_selective_archived_takes_bundling_for_all_active_reference_types(self):
        payload, seq_dir = self._seed_sample_project("closure_seq")

        # Remove the generic seeded archived take so we control every take folder explicitly.
        old_take = seq_dir / "takes" / "seg_0001_20261229-120000"
        for child in old_take.iterdir():
            child.unlink()
        old_take.rmdir()

        # Create 4 referenced archived takes (split source_take, audio_source_take, freeze.source_take, patch.source_take)
        # plus 1 unreferenced historical take.
        takes_spec = [
            ("seg_0001_20261229-100001", "2026-12-29T10:00:01Z", "seg_0001", True),
            ("seg_0001_20261229-100002", "2026-12-29T10:00:02Z", "seg_0001", True),
            ("seg_0001_20261229-100003", "2026-12-29T10:00:03Z", "seg_0001", True),
            ("patch_p1_20261229-100004", "2026-12-29T10:00:04Z", "patch_p1", True),
            ("seg_0001_20261229-090000", "2026-12-29T09:00:00Z", "seg_0001", False),
        ]
        manifest_takes = []
        for folder_name, created_id, stem, _referenced in takes_spec:
            tdir = seq_dir / "takes" / folder_name
            tdir.mkdir(parents=True, exist_ok=True)
            entry = {
                "index": 1,
                "stem": stem,
                "created": created_id,
                "timeline": {"box": "b1", "layout": "layout-placeholder"},
            }
            (tdir / f"{stem}.safetensors").write_bytes(_make_safetensors_bytes(entry))
            (tdir / f"{stem}.mp4").write_bytes(f"mp4-{created_id}".encode("utf-8"))
            manifest_takes.append(
                {
                    "index": 1,
                    "archived": created_id,
                    "folder": f"takes/{folder_name}",
                }
            )

        # Active manifest also has an active segment with created="2026-12-29T12:00:00Z"
        seq_manifest = json.loads((seq_dir / "manifest.json").read_text(encoding="utf-8"))
        seq_manifest["segments"][0]["created"] = "2026-12-29T12:00:00Z"
        seq_manifest["takes"] = manifest_takes
        (seq_dir / "manifest.json").write_text(json.dumps(seq_manifest, indent=2), encoding="utf-8")

        # Wire all four reference types + one reference to active manifest segment into timeline boxes.
        payload["timeline"]["boxes"] = [
            {
                "id": "b1",
                "frames": 22,
                "prompt": "Split clip",
                "source_take": "2026-12-29T10:00:01Z",
                "audio_source_take": "2026-12-29T10:00:02Z",
                "patches": [{"id": "p1", "source_take": "2026-12-29T10:00:04Z"}],
            },
            {
                "id": "b2",
                "frames": 22,
                "prompt": "Freeze clip",
                "freeze": {"source_take": "2026-12-29T10:00:03Z", "frame": 5},
            },
            {
                "id": "b3",
                "frames": 22,
                "prompt": "Active segment ref",
                "source_take": "2026-12-29T12:00:00Z",
            },
        ]

        archive_path = self.root / "selective.h3c-archive.zip"
        arch_manifest = project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(archive_path),
            folder_paths_mod=self.fp,
            include_archived_takes=False,
        )
        self.assertFalse(arch_manifest["include_archived_takes"])
        self.assertEqual(arch_manifest["missing_takes"], [])
        self.assertEqual(arch_manifest["missing_assets"], [])

        with zipfile.ZipFile(archive_path, "r") as zf:
            names = set(zf.namelist())
            for folder_name, _cid, stem, referenced in takes_spec:
                st_member = f"sequence/takes/{folder_name}/{stem}.safetensors"
                mp4_member = f"sequence/takes/{folder_name}/{stem}.mp4"
                if referenced:
                    self.assertIn(st_member, names)
                    self.assertIn(mp4_member, names)
                else:
                    self.assertNotIn(st_member, names)
                    self.assertNotIn(mp4_member, names)

            bundled_manifest = json.loads(zf.read("sequence/manifest.json").decode("utf-8"))
            kept_folders = {item["folder"] for item in bundled_manifest["takes"]}
            self.assertEqual(
                kept_folders,
                {
                    "takes/seg_0001_20261229-100001",
                    "takes/seg_0001_20261229-100002",
                    "takes/seg_0001_20261229-100003",
                    "takes/patch_p1_20261229-100004",
                },
            )

        # Verify clean round-trip restore unpacks all 4 referenced takes and omits the unreferenced take.
        clean_root = self.root / "selective_restore"
        clean_fp = _FakeFolderPaths(clean_root)
        clean_seq_root = Path(clean_fp.dirs["output"]) / "h3_sequences"
        clean_seq_root.mkdir(parents=True, exist_ok=True)
        project_archive.import_archive_from_path(
            str(archive_path),
            sequences_root=str(clean_seq_root),
            folder_paths_mod=clean_fp,
            allocate_sequence=lambda base: base,
            save_project=lambda new_id, **kw: {"id": new_id, **kw},
        )
        restored_takes = clean_seq_root / "closure_seq" / "takes"
        self.assertTrue((restored_takes / "seg_0001_20261229-100001" / "seg_0001.mp4").is_file())
        self.assertTrue((restored_takes / "seg_0001_20261229-100002" / "seg_0001.mp4").is_file())
        self.assertTrue((restored_takes / "seg_0001_20261229-100003" / "seg_0001.mp4").is_file())
        self.assertTrue((restored_takes / "patch_p1_20261229-100004" / "patch_p1.mp4").is_file())
        self.assertFalse((restored_takes / "seg_0001_20261229-090000").exists())

    def test_dangling_source_take_reported_in_archive_manifest(self):
        payload, seq_dir = self._seed_sample_project("dangling_seq")
        payload["timeline"]["boxes"][0]["source_take"] = "2026-12-29T00:00:01Z"
        payload["timeline"]["boxes"][0]["audio_source_take"] = "2026-12-29T00:00:02Z"
        payload["timeline"]["boxes"][1]["freeze"] = {"source_take": "2026-12-29T00:00:03Z", "frame": 0}
        payload["timeline"]["boxes"][1]["patches"] = [{"id": "p_missing", "source_take": "2026-12-29T00:00:04Z"}]

        expected_missing = [
            "2026-12-29T00:00:01Z",
            "2026-12-29T00:00:02Z",
            "2026-12-29T00:00:03Z",
            "2026-12-29T00:00:04Z",
        ]

        for include_all in (False, True):
            archive_path = self.root / f"dangling_{int(include_all)}.h3c-archive.zip"
            arch_manifest = project_archive.export_archive_to_path(
                payload,
                str(seq_dir),
                str(archive_path),
                folder_paths_mod=self.fp,
                include_archived_takes=include_all,
            )
            self.assertEqual(arch_manifest["missing_takes"], expected_missing)
            reported_take_assets = [
                item["created"] for item in arch_manifest["missing_assets"] if item.get("type") == "take"
            ]
            self.assertEqual(reported_take_assets, expected_missing)
            with zipfile.ZipFile(archive_path, "r") as zf:
                written_manifest = json.loads(zf.read("archive_manifest.json").decode("utf-8"))
                self.assertEqual(written_manifest["missing_takes"], expected_missing)

    def test_restore_collision_remaps_archived_take_safetensors_and_json_sidecar_layouts(self):
        payload, seq_dir = self._seed_sample_project("take_remap_seq")

        def _fake_layout_keys(tl_dict, index, context):
            digest = hashlib.sha256(
                json.dumps(
                    {
                        "box": tl_dict["boxes"][index]["id"],
                        "seed": tl_dict["boxes"][index].get("seed"),
                        "context": context,
                        "audio": tl_dict.get("audio_clips"),
                        "pictures": tl_dict.get("pictures"),
                    },
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()
            return (digest,)

        payload["timeline"]["boxes"][0]["seed"] = 11
        payload["timeline"]["boxes"][0]["source_take"] = "2026-12-29T11:11:11Z"

        old_active_layout = _fake_layout_keys(payload["timeline"], 0, 39)[0]
        # Archived take rendered with a distinct historical seed (77) and custom context_frames (19).
        seeded_old_tl = copy.deepcopy(payload["timeline"])
        seeded_old_tl["boxes"][0]["seed"] = 77
        old_take_layout = _fake_layout_keys(seeded_old_tl, 0, 19)[0]
        self.assertNotEqual(old_active_layout, old_take_layout)

        take_dir = seq_dir / "takes" / "seg_0001_20261229-120000"
        tensor_payload = b"\x10\x20\x30\x40\x50\x60\x70\x80" * 16
        archived_entry = {
            "index": 1,
            "stem": "seg_0001",
            "created": "2026-12-29T11:11:11Z",
            "settings": {"context_frames": 19},
            "timeline": {
                "box": "b1",
                "seed": 77,
                "layout": old_take_layout,
                "memories": [{"box": "b1", "layout": old_active_layout}],
            },
        }
        (take_dir / "seg_0001.safetensors").write_bytes(
            _make_safetensors_bytes(archived_entry, tensor_payload=tensor_payload, extra_meta={"format": "pt"})
        )
        sidecar_entry = {
            "index": 1,
            "stem": "seg_0001",
            "created": "2026-12-29T11:11:11Z",
            "settings": {"context_frames": 19},
            "timeline": {
                "box": "b1",
                "seed": 77,
                "layout": old_take_layout,
                "memories": [{"box": "b1", "layout": old_active_layout}],
            },
        }
        (take_dir / "seg_0001.json").write_text(json.dumps(sidecar_entry, indent=2), encoding="utf-8")

        # Match store.py: manifest["takes"] contains ONLY lightweight folder pointers (no inline timeline dict).
        seq_manifest = json.loads((seq_dir / "manifest.json").read_text(encoding="utf-8"))
        seq_manifest["segments"][0]["timeline"] = {
            "box": "b1",
            "seed": 11,
            "layout": old_active_layout,
            "memories": [{"box": "b1", "layout": old_active_layout}],
        }
        seq_manifest["segments"][0]["settings"] = {"context_frames": 39}
        seq_manifest["takes"] = [
            {"index": 1, "archived": "2026-12-29T11:11:11Z", "folder": "takes/seg_0001_20261229-120000"}
        ]
        (seq_dir / "manifest.json").write_text(json.dumps(seq_manifest, indent=2), encoding="utf-8")

        archive_path = self.root / "take_remap.h3c-archive.zip"
        project_archive.export_archive_to_path(
            payload,
            str(seq_dir),
            str(archive_path),
            folder_paths_mod=self.fp,
            include_archived_takes=False,
        )

        # Restore into a target workspace with a colliding external audio file.
        collide_root = self.root / "take_remap_collide"
        collide_fp = _FakeFolderPaths(collide_root)
        collide_seq_root = Path(collide_fp.dirs["output"]) / "h3_sequences"
        collide_seq_root.mkdir(parents=True, exist_ok=True)
        (Path(collide_fp.dirs["input"]) / "audio").mkdir(parents=True, exist_ok=True)
        (Path(collide_fp.dirs["input"]) / "audio" / "score.wav").write_bytes(b"colliding-audio-bytes")

        result = project_archive.import_archive_from_path(
            str(archive_path),
            sequences_root=str(collide_seq_root),
            folder_paths_mod=collide_fp,
            allocate_sequence=lambda base: "take_remap_seq_import_1",
            save_project=lambda new_id, **kw: {"id": new_id, **kw},
            compute_layout_keys=_fake_layout_keys,
        )

        remapped_tl = result["project"]["timeline"]
        self.assertEqual(
            remapped_tl["audio_clips"][0]["file"]["subfolder"],
            "h3c_imports/take_remap_seq_import_1/audio",
        )
        expected_new_active_layout = _fake_layout_keys(remapped_tl, 0, 39)[0]
        seeded_new_tl = copy.deepcopy(remapped_tl)
        seeded_new_tl["boxes"][0]["seed"] = 77
        expected_new_take_layout = _fake_layout_keys(seeded_new_tl, 0, 19)[0]
        self.assertNotEqual(expected_new_take_layout, old_take_layout)

        restored_seq = collide_seq_root / "take_remap_seq_import_1"
        restored_manifest = json.loads((restored_seq / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(restored_manifest["segments"][0]["timeline"]["layout"], expected_new_active_layout)
        self.assertEqual(
            restored_manifest["segments"][0]["timeline"]["memories"][0]["layout"],
            expected_new_active_layout,
        )

        # Verify restored archived take .safetensors header was rewritten AND tensor payload bytes are untouched.
        restored_st = restored_seq / "takes" / "seg_0001_20261229-120000" / "seg_0001.safetensors"
        header, payload_bytes = _read_safetensors_parts(restored_st)
        self.assertEqual(payload_bytes, tensor_payload)
        self.assertEqual(header["__metadata__"]["format"], "pt")
        restored_h3c = json.loads(header["__metadata__"]["h3c"])
        self.assertEqual(restored_h3c["timeline"]["layout"], expected_new_take_layout)
        self.assertEqual(restored_h3c["timeline"]["memories"][0]["layout"], expected_new_active_layout)

        # Verify restored take .json sidecar was also updated.
        restored_sidecar = json.loads(
            (restored_seq / "takes" / "seg_0001_20261229-120000" / "seg_0001.json").read_text(encoding="utf-8")
        )
        self.assertEqual(restored_sidecar["timeline"]["layout"], expected_new_take_layout)
        self.assertEqual(restored_sidecar["timeline"]["memories"][0]["layout"], expected_new_active_layout)


class ProjectStoreAndRoutesArchiveTest(unittest.TestCase):
    """Offline tests for project_store (takes.busy, LOCK release, project_take_refs rollback) and HTTP routes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-archive-store-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fp = _FakeFolderPaths(self.root)
        self.seq_root = Path(self.fp.dirs["output"]) / "h3_sequences"
        self.seq_root.mkdir(parents=True, exist_ok=True)

    def _load_project_store_with_stubs(self):
        saved_modules = {}
        stub_names = [
            "folder_paths",
            "h3_continuity.studio_db",
            "h3_continuity.nodes",
            "h3_continuity.store",
            "h3_continuity.takes",
            "h3_continuity.timeline",
            "h3_continuity.project_store",
        ]
        pkg = sys.modules.get("h3_continuity")
        _MISSING = object()
        saved_pkg_attrs = {}
        for name in stub_names:
            saved_modules[name] = sys.modules.get(name)
            if pkg is not None and name.startswith("h3_continuity."):
                attr = name.split(".", 1)[1]
                saved_pkg_attrs[attr] = getattr(pkg, attr, _MISSING)

        def _restore_modules():
            for name, mod in saved_modules.items():
                if mod is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = mod
            if pkg is not None:
                for attr, val in saved_pkg_attrs.items():
                    if val is _MISSING:
                        if hasattr(pkg, attr):
                            delattr(pkg, attr)
                    else:
                        setattr(pkg, attr, val)

        def _install_submod(fq_name, mod):
            sys.modules[fq_name] = mod
            if pkg is not None and fq_name.startswith("h3_continuity."):
                setattr(pkg, fq_name.split(".", 1)[1], mod)

        self.addCleanup(_restore_modules)

        fp_mod = types.ModuleType("folder_paths")
        fp_mod.get_directory_by_type = self.fp.get_directory_by_type
        fp_mod.is_within_directory = self.fp.is_within_directory
        fp_mod.get_output_directory = lambda: self.fp.dirs["output"]
        fp_mod.get_user_directory = lambda: str(self.root / "user")
        sys.modules["folder_paths"] = fp_mod

        sys.modules.pop("h3_continuity.studio_db", None)
        if pkg is not None and hasattr(pkg, "studio_db"):
            delattr(pkg, "studio_db")
        studio_db = importlib.import_module("h3_continuity.studio_db")
        db_path = self.root / "studio.sqlite3"
        orig_db_path = studio_db.db_path
        studio_db.db_path = lambda: str(db_path)
        self.addCleanup(setattr, studio_db, "db_path", orig_db_path)

        read_lock_events = []

        @contextmanager
        def _seq_read_lock(folder):
            read_lock_events.append(("enter", folder))
            try:
                yield
            finally:
                read_lock_events.append(("exit", folder))

        @contextmanager
        def _seq_lock(folder):
            yield

        nodes_mod = types.ModuleType("h3_continuity.nodes")
        nodes_mod.sequences_root = lambda: str(self.seq_root)
        nodes_mod.sequence_read_lock = _seq_read_lock
        nodes_mod.sequence_lock = _seq_lock
        _install_submod("h3_continuity.nodes", nodes_mod)

        store_mod = types.ModuleType("h3_continuity.store")
        store_mod.sequence_dir = lambda root, name: os.path.join(root, name)
        store_mod.validate_name = lambda name: str(name).strip()
        _install_submod("h3_continuity.store", store_mod)

        busy_state = {"busy": False}
        takes_mod = types.ModuleType("h3_continuity.takes")
        takes_mod.BUSY = "Sequence is currently busy rendering."
        takes_mod.busy = lambda folder: busy_state["busy"]
        _install_submod("h3_continuity.takes", takes_mod)

        timeline_mod = types.ModuleType("h3_continuity.timeline")
        timeline_mod.EMPTY = {"version": 1, "boxes": []}
        _install_submod("h3_continuity.timeline", timeline_mod)

        sys.modules.pop("h3_continuity.project_store", None)
        if pkg is not None and hasattr(pkg, "project_store"):
            delattr(pkg, "project_store")
        ps = importlib.import_module("h3_continuity.project_store")
        return ps, studio_db, busy_state, read_lock_events

    def test_project_store_export_checks_busy_uses_read_lock_and_releases_global_lock(self):
        ps, studio_db, busy_state, read_lock_events = self._load_project_store_with_stubs()
        seq_dir = self.seq_root / "alpha_seq"
        seq_dir.mkdir(parents=True, exist_ok=True)
        (seq_dir / "seg_0001.mp4").write_bytes(b"video")

        ps.save_current(
            "proj_alpha",
            title="Alpha",
            sequence="alpha_seq",
            timeline={"version": 1, "boxes": []},
            story_settings={},
            folder="General",
            _notify=False,
        )

        # 1. takes.busy blocks both check_export_archive and export_archive
        busy_state["busy"] = True
        with self.assertRaisesRegex(ValueError, "busy"):
            ps.check_export_archive("proj_alpha")
        with self.assertRaisesRegex(ValueError, "busy"):
            ps.export_archive("proj_alpha", str(self.root / "busy.zip"))

        # 2. When not busy, export_archive uses sequence_read_lock and releases ps.LOCK before zip I/O
        busy_state["busy"] = False
        lock_was_free_during_zip = {"free": False}
        orig_export = project_archive.export_archive_to_path

        def _spy_export(*args, **kwargs):
            # Another thread must be able to acquire ps.LOCK without blocking during zip I/O!
            acquired = [False]

            def _probe():
                if ps.LOCK.acquire(blocking=False):
                    acquired[0] = True
                    ps.LOCK.release()

            t = threading.Thread(target=_probe)
            t.start()
            t.join(timeout=2.0)
            lock_was_free_during_zip["free"] = acquired[0]
            return orig_export(*args, **kwargs)

        out_zip = self.root / "alpha.h3c-archive.zip"
        with mock.patch.object(project_archive, "export_archive_to_path", side_effect=_spy_export):
            ps.export_archive("proj_alpha", str(out_zip))

        self.assertTrue(lock_was_free_during_zip["free"], "project_store.LOCK must not be held across zip I/O")
        self.assertTrue(any(ev[0] == "enter" for ev in read_lock_events))
        self.assertTrue(out_zip.is_file())

    def test_project_store_import_rollback_deletes_project_take_refs(self):
        ps, studio_db, _busy, _events = self._load_project_store_with_stubs()
        seq_dir = self.seq_root / "ref_seq"
        seq_dir.mkdir(parents=True, exist_ok=True)
        (seq_dir / "seg_0001.mp4").write_bytes(b"video")
        ps.save_current(
            "proj_ref",
            title="Ref Project",
            sequence="ref_seq",
            timeline={"version": 1, "boxes": [{"id": "b1", "created": "20261229-120000"}]},
            story_settings={},
            folder="General",
            _notify=False,
        )
        out_zip = self.root / "ref.h3c-archive.zip"
        ps.export_archive("proj_ref", str(out_zip))

        # Force meta_upsert to fail AFTER save_current wrote projects + project_take_refs
        with mock.patch.object(studio_db, "meta_upsert", side_effect=RuntimeError("simulated meta_upsert failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated meta_upsert failure"):
                ps.import_archive(str(out_zip))

        with studio_db.transaction() as db:
            proj_ids = [r[0] for r in db.execute("SELECT id FROM projects").fetchall()]
            ref_owners = [r[0] for r in db.execute("SELECT owner_id FROM project_take_refs").fetchall()]
        self.assertEqual(proj_ids, ["proj_ref"])
        self.assertTrue(all(owner == "proj_ref" for owner in ref_owners))

    def test_routes_preflight_upload_caps_and_cancellation_cleanup(self):
        # Load routes.project_export_archive & routes.project_import_archive with lightweight web stubs
        # when aiohttp/av are absent in bare sandbox python3.
        saved_modules = {}
        stub_names = [
            "av",
            "aiohttp",
            "h3_continuity.routes",
        ]
        for name in stub_names:
            saved_modules[name] = sys.modules.get(name)

        class _StubResponse:
            def __init__(self, data=None, status=200, headers=None):
                self.data = data
                self.status = status
                self.headers = headers or {}

        class _StubStreamResponse(_StubResponse):
            def __init__(self, status=200, headers=None):
                super().__init__(data=None, status=status, headers=headers)
                self.written = bytearray()
                self.eof = False

            async def prepare(self, request):
                return self

            async def write(self, chunk):
                self.written.extend(chunk)

            async def write_eof(self):
                self.eof = True

        fake_web = types.SimpleNamespace(
            Response=_StubResponse,
            StreamResponse=_StubStreamResponse,
            json_response=lambda data, status=200: _StubResponse(data=data, status=status),
        )

        # Build minimal fake request / multipart reader for testing route handlers directly
        class _FakeField:
            def __init__(self, name, chunks):
                self.name = name
                self._chunks = list(chunks)

            async def read_chunk(self, size=65536):
                if not self._chunks:
                    return b""
                return self._chunks.pop(0)

        class _FakeMultipartReader:
            def __init__(self, fields):
                self._fields = list(fields)

            async def next(self):
                if not self._fields:
                    return None
                return self._fields.pop(0)

        class _FakeRequest:
            def __init__(self, *, match_info=None, query=None, content_type="application/json", fields=None):
                self.match_info = match_info or {}
                self.query = query or {}
                self.content_type = content_type
                self._fields = fields or []

            async def multipart(self):
                return _FakeMultipartReader(self._fields)

        # Test route handler logic via a lightweight namespace importing just the handler functions
        # if full routes module cannot be imported without ComfyUI dependencies.
        routes_mod = None
        try:
            routes_mod = importlib.import_module("h3_continuity.routes")
        except Exception:
            # Verify the route functions' source directly via exec in a controlled module namespace
            routes_src = Path(__file__).resolve().parents[1] / "h3_continuity" / "routes.py"
            source = routes_src.read_text(encoding="utf-8")
            import ast

            tree = ast.parse(source)
            wanted = {
                "_ARCHIVE_FOLDER_FIELD_MAX_BYTES",
                "_archive_download_name",
                "_create_export_archive_temp",
                "_open_import_upload_temp",
                "_cleanup_import_upload_temp",
                "project_export_archive",
                "project_import_archive",
            }
            selected = [
                node
                for node in tree.body
                if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted)
                or (
                    isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id in wanted for t in node.targets)
                )
            ]
            mod_tree = ast.Module(body=selected, type_ignores=[])
            ns = {
                "asyncio": asyncio,
                "os": os,
                "re": __import__("re"),
                "sqlite3": sqlite3,
                "tempfile": tempfile,
                "threading": threading,
                "web": fake_web,
                "project_archive": project_archive,
                "studio_db": types.SimpleNamespace(StudioStorageError=type("StudioStorageError", (Exception,), {})),
                "_storage_error_response": lambda err, route="": fake_web.json_response({"error": str(err)}, status=503),
                "_FAST_EXECUTOR": None,
                "_SEQUENCE_EXECUTOR": None,
                "continuity": types.SimpleNamespace(sequences_root=lambda: str(self.seq_root)),
                "project_store": types.SimpleNamespace(),
            }

            def _run(executor, fn, *args, **kwargs):
                loop = asyncio.get_running_loop()
                return loop.run_in_executor(None, lambda: fn(*args, **kwargs))

            ns["_run"] = _run
            exec(compile(mod_tree, str(routes_src), "exec"), ns)
            routes_mod = types.SimpleNamespace(**ns)

        def _resp_json(resp):
            if hasattr(resp, "data"):
                return resp.data
            return json.loads(resp.body.decode("utf-8"))

        async def _exercise():
            with mock.patch.object(routes_mod.continuity, "sequences_root", return_value=str(self.seq_root)):
                # 1. Preflight returns filename and surfaces busy error as 400
                with mock.patch.object(
                    routes_mod.project_store,
                    "check_export_archive",
                    side_effect=lambda pid: {"ok": True, "project_id": pid, "sequence": "harbor_seq"},
                    create=True,
                ):
                    req_ok = _FakeRequest(match_info={"id": "p1"}, query={"preflight": "1"})
                    resp_ok = await routes_mod.project_export_archive(req_ok)
                    self.assertEqual(resp_ok.status, 200)
                    self.assertEqual(_resp_json(resp_ok)["filename"], "harbor_seq.h3c-archive.zip")

                def _busy_check(pid):
                    raise ValueError("Sequence is currently busy rendering.")

                with mock.patch.object(routes_mod.project_store, "check_export_archive", side_effect=_busy_check, create=True):
                    resp_busy = await routes_mod.project_export_archive(req_ok)
                    self.assertEqual(resp_busy.status, 400)
                    self.assertIn("busy", _resp_json(resp_busy)["error"])

                # 2. Folder field > 4096 bytes rejected with HTTP 400
                req_big_folder = _FakeRequest(
                    content_type="multipart/form-data",
                    fields=[_FakeField("folder", [b"x" * 2048, b"y" * 2049])],
                )
                resp_big_folder = await routes_mod.project_import_archive(req_big_folder)
                self.assertEqual(resp_big_folder.status, 400)
                self.assertIn("Folder field", _resp_json(resp_big_folder)["error"])

                # 3. Upload exceeding ARCHIVE_MAX_BYTES rejected with HTTP 400 and temp file cleaned up
                before_files = set(os.listdir(self.seq_root))
                with mock.patch.object(project_archive, "ARCHIVE_MAX_BYTES", 1024):
                    req_big_upload = _FakeRequest(
                        content_type="multipart/form-data",
                        fields=[_FakeField("archive", [b"A" * 600, b"B" * 600])],
                    )
                    resp_big_upload = await routes_mod.project_import_archive(req_big_upload)
                self.assertEqual(resp_big_upload.status, 400)
                self.assertIn("maximum upload size", _resp_json(resp_big_upload)["error"])
                self.assertEqual(set(os.listdir(self.seq_root)), before_files)

                # 4. Cancellation mid-export sets cancel_event, awaits worker, and cleans up temp file
                started = threading.Event()
                saw_cancel = threading.Event()

                def _slow_export(pid, tmp_path, *, include_archived_takes=False, cancel_event=None):
                    started.set()
                    with open(tmp_path, "wb") as f:
                        f.write(b"partial")
                        if cancel_event is not None and cancel_event.wait(timeout=3.0):
                            saw_cancel.set()
                            raise RuntimeError("cancelled")
                    return {"metadata": {"sequence": "slow"}}

                with mock.patch.object(routes_mod.project_store, "export_archive", side_effect=_slow_export, create=True):
                    req_export = _FakeRequest(match_info={"id": "p1"}, query={"include_archived_takes": "0"})
                    task = asyncio.create_task(routes_mod.project_export_archive(req_export))
                    await asyncio.get_running_loop().run_in_executor(None, lambda: started.wait(timeout=2.0))
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.assertTrue(saw_cancel.is_set(), "cancel_event must be signalled on client disconnect")
                    self.assertEqual(set(os.listdir(self.seq_root)), before_files)

                    # 5. Cancellation during temp-file creation still cleans up the created temp file
                    tmp_started = threading.Event()
                    allow_tmp_return = threading.Event()
                    orig_create_tmp = routes_mod._create_export_archive_temp

                    def _slow_create_tmp(stage_dir):
                        path = orig_create_tmp(stage_dir)
                        tmp_started.set()
                        allow_tmp_return.wait(timeout=3.0)
                        return path

                    with mock.patch.object(routes_mod, "_create_export_archive_temp", side_effect=_slow_create_tmp):
                        req_tmp_cancel = _FakeRequest(match_info={"id": "p1"}, query={"include_archived_takes": "0"})
                        task2 = asyncio.create_task(routes_mod.project_export_archive(req_tmp_cancel))
                        await asyncio.get_running_loop().run_in_executor(None, lambda: tmp_started.wait(timeout=2.0))
                        task2.cancel()
                        allow_tmp_return.set()
                        with self.assertRaises(asyncio.CancelledError):
                            await task2
                    self.assertEqual(set(os.listdir(self.seq_root)), before_files)

        asyncio.run(_exercise())


if __name__ == "__main__":
    unittest.main()
