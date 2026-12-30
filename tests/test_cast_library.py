"""Unit tests for workspace Cast asset library (`h3_continuity.cast_library`)."""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_fake_folder_paths(base_dir: str):
    input_dir = os.path.join(base_dir, "input")
    output_dir = os.path.join(base_dir, "output")
    temp_dir = os.path.join(base_dir, "temp")
    user_dir = os.path.join(base_dir, "user_projects")
    for d in (input_dir, output_dir, temp_dir, user_dir):
        os.makedirs(d, exist_ok=True)

    fp = types.ModuleType("folder_paths")
    fp.get_input_directory = lambda: input_dir
    fp.get_output_directory = lambda: output_dir
    fp.get_temp_directory = lambda: temp_dir
    fp.get_system_user_directory = lambda name="h3c_projects": user_dir

    def _by_type(folder_type: str) -> str:
        mapping = {"input": input_dir, "output": output_dir, "temp": temp_dir}
        if folder_type not in mapping:
            raise ValueError(f"Unknown folder type: {folder_type}")
        return mapping[folder_type]

    def _is_within(root: str, target: str) -> bool:
        try:
            return os.path.commonpath([os.path.realpath(root), os.path.realpath(target)]) == os.path.realpath(root)
        except ValueError:
            return False

    def _annotated(name: str) -> str:
        for suffix, ftype in (("[output]", "output"), ("[input]", "input"), ("[temp]", "temp")):
            if name.endswith(suffix):
                rel = name[: -(len(suffix) + 1)]
                return os.path.join(_by_type(ftype), rel)
        return os.path.join(input_dir, name)

    fp.get_directory_by_type = _by_type
    fp.is_within_directory = _is_within
    fp.get_annotated_filepath = _annotated
    return fp, {"input": input_dir, "output": output_dir, "temp": temp_dir, "user": user_dir}


def _load_modules(fake_fp):
    sys.modules["folder_paths"] = fake_fp
    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
    from h3_continuity import cast_library, studio_db
    return cast_library, studio_db


class CastLibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.prior_fp = sys.modules.get("folder_paths")
        self.addCleanup(self._restore_fp)

        fake_fp, self.dirs = _make_fake_folder_paths(self.tmpdir.name)
        self.cast_library, self.studio_db = _load_modules(fake_fp)
        self.db_file = os.path.join(self.dirs["user"], "studio.sqlite3")
        real_path = self.studio_db._canonical_path(self.db_file)
        self.studio_db._ensure_schema(self.db_file, real_path)
        self.studio_db._MIGRATED_PATHS.add(real_path)

    def _restore_fp(self):
        if self.prior_fp is None:
            sys.modules.pop("folder_paths", None)
        else:
            sys.modules["folder_paths"] = self.prior_fp

    def _write_file(self, folder: str, rel: str, content: bytes) -> str:
        full = os.path.join(self.dirs[folder], rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(content)
        return full

    def test_save_entity_copies_media_survives_source_deletion_and_imports_cleanly(self):
        src_pic1 = self._write_file("input", "proj_a/mara_front.png", b"\x89PNG-front")
        src_pic2 = self._write_file("input", "proj_a/mara_side.png", b"\x89PNG-side")
        src_pic3 = self._write_file("output", "proj_a/mara_close.png", b"\x89PNG-close")
        src_voice = self._write_file("input", "proj_a/mara_voice.wav", b"RIFF-voice-bytes")

        source_timeline = {
            "bible": {
                "next": 2,
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Mara",
                        "description": "Detective in a dark wool coat",
                        "voice": "Low, calm alto",
                        "pictures": ["image17", "image18", "image19", "image1"],
                        "voice_clip": "audio4",
                        "looks": [],
                    }
                ],
            },
            "pictures": [
                {"slot": "image17", "file": {"filename": "mara_front.png", "subfolder": "proj_a", "type": "input"}, "title": "Mara front"},
                {"slot": "image18", "file": {"filename": "mara_side.png", "subfolder": "proj_a", "type": "input"}, "title": "Mara side"},
                {"slot": "image19", "file": {"filename": "mara_close.png", "subfolder": "proj_a", "type": "output"}, "title": "Mara close"},
            ],
            "voice_clips": [
                {"slot": "audio4", "file": {"filename": "mara_voice.wav", "subfolder": "proj_a", "type": "input"}},
            ],
            "boxes": [
                {"id": "b1", "prompt": "Mara walks into the rain.", "frames": 81},
            ],
        }

        created = self.cast_library.create_asset(
            timeline=source_timeline,
            entity_id="e1",
            tags=["hero", "detective", "Hero"],
            source_project_id="proj_a",
            path=self.db_file,
        )
        self.assertTrue(created["ok"])
        asset = created["asset"]
        self.assertEqual(asset["name"], "Mara")
        self.assertEqual(asset["kind"], "character")
        self.assertEqual(asset["description"], "Detective in a dark wool coat")
        self.assertEqual(asset["voice"], "Low, calm alto")
        self.assertEqual(asset["tags"], ["hero", "detective"])
        self.assertEqual(len(asset["pictures"]), 3)
        self.assertIsNotNone(asset["voice_clip"])
        # Wired image1 slot is cleanly reported as skipped
        self.assertEqual(len(created["skipped_pictures"]), 1)
        self.assertEqual(created["skipped_pictures"][0]["slot"], "image1")

        # Delete ALL source project media files — workspace asset media must survive!
        for p in (src_pic1, src_pic2, src_pic3, src_voice):
            os.unlink(p)

        for pic in asset["pictures"]:
            resolved = self.cast_library.resolve_asset_media_path(asset["id"], pic["filename"], path=self.db_file)
            self.assertIsNotNone(resolved)
            self.assertTrue(os.path.isfile(resolved))
        resolved_voice = self.cast_library.resolve_asset_media_path(
            asset["id"], asset["voice_clip"]["filename"], path=self.db_file
        )
        self.assertIsNotNone(resolved_voice)
        self.assertTrue(os.path.isfile(resolved_voice))

        # Import into a target project that ALREADY occupies image17, mentions @image18, and uses audio4!
        target_timeline = {
            "bible": {
                "next": 2,
                "entities": [
                    {
                        "id": "e1",
                        "kind": "place",
                        "name": "Existing Diner",
                        "description": "Neon diner at midnight",
                        "pictures": ["image17"],
                        "looks": [],
                    }
                ],
            },
            "pictures": [
                {"slot": "image17", "file": {"filename": "diner.png", "subfolder": "", "type": "input"}, "title": "Diner"},
            ],
            "voice_clips": [],
            "audio_clips": [
                {"slot": "audio4", "file": {"filename": "rain.wav", "subfolder": "", "type": "input"}, "start": 0, "duration": 5.0},
            ],
            "boxes": [
                {"id": "b1", "prompt": "Keep this exact prompt with @image18 intact.", "frames": 81},
            ],
        }

        imported = self.cast_library.import_assets(
            asset_ids=[asset["id"]],
            timeline=target_timeline,
            path=self.db_file,
        )
        self.assertTrue(imported["ok"])
        self.assertEqual(len(imported["imported"]), 1)
        rec = imported["imported"][0]
        self.assertEqual(rec["entity_id"], "e2")
        # image17 is occupied and @image18 is mentioned in box prompt, so must allocate image19, image20, image21!
        self.assertEqual(rec["pictures"], ["image19", "image20", "image21"])
        # audio4 is occupied by audio_clips, so must allocate audio5!
        self.assertEqual(rec["voice_clip"], "audio5")

        # Existing entity, occupied slots, and clip prompts remain completely untouched
        self.assertEqual(target_timeline["boxes"][0]["prompt"], "Keep this exact prompt with @image18 intact.")
        self.assertEqual(imported["bible"]["next"], 3)
        self.assertEqual(imported["pictures"][0]["slot"], "image17")
        self.assertEqual(imported["pictures"][0]["file"]["filename"], "diner.png")

        # Verify copied files in ComfyUI input/h3c_cast_imports/ exist and survive workspace asset deletion!
        imported_files = []
        for pic in imported["pictures"][1:]:
            self.assertEqual(pic["file"]["type"], "input")
            self.assertEqual(pic["file"]["subfolder"], "h3c_cast_imports")
            full_path = os.path.join(self.dirs["input"], pic["file"]["subfolder"], pic["file"]["filename"])
            self.assertTrue(os.path.isfile(full_path))
            imported_files.append(full_path)
        vc_file = imported["voice_clips"][0]["file"]
        vc_full = os.path.join(self.dirs["input"], vc_file["subfolder"], vc_file["filename"])
        self.assertTrue(os.path.isfile(vc_full))
        imported_files.append(vc_full)

        # Updating or deleting the workspace asset must NOT break or delete the target project's imported media
        updated = self.cast_library.update_asset(
            asset["id"],
            name="Mara Updated",
            description="Changed in library",
            tags=["season2"],
            path=self.db_file,
        )
        self.assertEqual(updated["asset"]["name"], "Mara Updated")
        # Target project entity copy is still "Mara"
        self.assertEqual(imported["bible"]["entities"][1]["name"], "Mara")

        deleted = self.cast_library.delete_asset(asset["id"], path=self.db_file)
        self.assertTrue(deleted["deleted"])
        self.assertIsNone(self.cast_library.get_asset(asset["id"], path=self.db_file))
        for path in imported_files:
            self.assertTrue(os.path.isfile(path))

    def test_search_kind_and_tag_filtering(self):
        self.cast_library.create_asset(
            name="Mara",
            kind="character",
            description="Detective",
            tags=["lead", "noir"],
            path=self.db_file,
        )
        self.cast_library.create_asset(
            name="Neon Diner",
            kind="place",
            description="Late-night chrome diner",
            tags=["noir", "interior"],
            path=self.db_file,
        )
        self.cast_library.create_asset(
            name="Brass Compass",
            kind="prop",
            description="Cracked antique compass",
            tags=["artifact"],
            path=self.db_file,
        )

        all_res = self.cast_library.list_assets(path=self.db_file)
        self.assertEqual(all_res["counts"], {"all": 3, "character": 1, "place": 1, "prop": 1})
        self.assertEqual(all_res["tags"], ["artifact", "interior", "lead", "noir"])

        places = self.cast_library.list_assets(kind="place", path=self.db_file)
        self.assertEqual([a["name"] for a in places["assets"]], ["Neon Diner"])

        noir = self.cast_library.list_assets(tag="NOIR", path=self.db_file)
        self.assertEqual({a["name"] for a in noir["assets"]}, {"Mara", "Neon Diner"})

        searched = self.cast_library.list_assets(q="compass", path=self.db_file)
        self.assertEqual([a["name"] for a in searched["assets"]], ["Brass Compass"])

    def test_path_traversal_is_blocked(self):
        outside = os.path.join(self.tmpdir.name, "secret.png")
        with open(outside, "wb") as handle:
            handle.write(b"secret")

        with self.assertRaises(ValueError):
            self.cast_library.create_asset(
                name="Evil",
                kind="character",
                pictures=[{"file": {"filename": "../secret.png", "subfolder": "", "type": "input"}}],
                path=self.db_file,
            )

        with self.assertRaises(ValueError):
            self.cast_library.create_asset(
                name="EvilAnnotated",
                kind="character",
                pictures=["../secret.png [input]"],
                path=self.db_file,
            )

        with self.assertRaises(ValueError):
            self.cast_library.create_asset(
                name="EvilVoice",
                kind="character",
                voice_clip={"filename": "../secret.png", "subfolder": "", "type": "input"},
                path=self.db_file,
            )

        created = self.cast_library.create_asset(name="Safe", kind="prop", path=self.db_file)
        aid = created["asset"]["id"]
        self.assertIsNone(self.cast_library.resolve_asset_media_path(aid, "../secret.png", path=self.db_file))
        self.assertIsNone(self.cast_library.resolve_asset_media_path(aid, "..", path=self.db_file))
        with self.assertRaises(ValueError):
            self.cast_library.resolve_asset_media_path("../escape", "pic.png", path=self.db_file)


if __name__ == "__main__":
    unittest.main()
