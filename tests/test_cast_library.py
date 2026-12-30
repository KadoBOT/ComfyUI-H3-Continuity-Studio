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

    def test_duplicate_asset_id_preserves_existing_media(self):
        self._write_file("input", "orig.png", b"\x89PNG-ORIGINAL")
        self._write_file("input", "orig.wav", b"RIFF-ORIGINAL")
        self._write_file("input", "other.png", b"\x89PNG-OTHER")

        first = self.cast_library.create_asset(
            asset_id="hero_1",
            name="Hero Original",
            kind="character",
            pictures=[{"file": {"filename": "orig.png", "subfolder": "", "type": "input"}}],
            voice_clip={"filename": "orig.wav", "subfolder": "", "type": "input"},
            path=self.db_file,
        )
        orig_pic_name = first["asset"]["pictures"][0]["filename"]
        orig_voice_name = first["asset"]["voice_clip"]["filename"]

        with self.assertRaises(FileExistsError):
            self.cast_library.create_asset(
                asset_id="hero_1",
                name="Hero Duplicate",
                kind="character",
                pictures=[{"file": {"filename": "other.png", "subfolder": "", "type": "input"}}],
                path=self.db_file,
            )

        # Case-variant duplicate ID must also fail before touching disk (Windows/macOS safety).
        with self.assertRaises(FileExistsError):
            self.cast_library.create_asset(
                asset_id="Hero_1",
                name="Hero Case Variant",
                kind="character",
                pictures=[{"file": {"filename": "other.png", "subfolder": "", "type": "input"}}],
                path=self.db_file,
            )

        # Pre-existing media folder on disk without a DB row must raise conflict and never be deleted.
        orphan_dir = os.path.join(self.cast_library.media_root(path=self.db_file), "preexisting_dir")
        os.makedirs(orphan_dir, exist_ok=True)
        sentinel = os.path.join(orphan_dir, "keep.png")
        with open(sentinel, "wb") as fh:
            fh.write(b"\x89PNG-KEEP")
        with self.assertRaises(FileExistsError):
            self.cast_library.create_asset(
                asset_id="preexisting_dir",
                name="Should Not Wipe",
                kind="character",
                pictures=[{"file": {"filename": "other.png", "subfolder": "", "type": "input"}}],
                path=self.db_file,
            )
        self.assertTrue(os.path.isfile(sentinel))

        # Original asset and its workspace media files must remain completely intact!
        pic_path = self.cast_library.resolve_asset_media_path("hero_1", orig_pic_name, path=self.db_file)
        voice_path = self.cast_library.resolve_asset_media_path("hero_1", orig_voice_name, path=self.db_file)
        self.assertIsNotNone(pic_path)
        self.assertIsNotNone(voice_path)
        with open(pic_path, "rb") as fh:
            self.assertEqual(fh.read(), b"\x89PNG-ORIGINAL")
        with open(voice_path, "rb") as fh:
            self.assertEqual(fh.read(), b"RIFF-ORIGINAL")

    def test_rejects_colon_trailing_dot_and_stored_xss_extensions(self):
        for bad_id in ("hero:1", "C:evil", "hero.", "hero..1", "hero.1", ".leading", "CON", "nul", "Com1", "lpt9"):
            with self.assertRaises(ValueError, msg=f"Should reject asset_id={bad_id!r}"):
                self.cast_library.create_asset(asset_id=bad_id, name="Bad", kind="prop", path=self.db_file)

        self._write_file("input", "xss.svg", b"<svg onload=alert(1)></svg>")
        self._write_file("input", "xss.html", b"<script>alert(1)</script>")

        with self.assertRaises(ValueError):
            self.cast_library.create_asset(
                name="SvgPic",
                kind="character",
                pictures=[{"file": {"filename": "xss.svg", "subfolder": "", "type": "input"}}],
                path=self.db_file,
            )
        with self.assertRaises(ValueError):
            self.cast_library.create_asset(
                name="HtmlVoice",
                kind="character",
                voice_clip={"filename": "xss.html", "subfolder": "", "type": "input"},
                path=self.db_file,
            )

        self.assertIsNone(self.cast_library.media_content_type("pic_01.svg"))
        self.assertIsNone(self.cast_library.media_content_type("pic_01.html"))
        self.assertIsNone(self.cast_library.media_content_type("pic:01.png"))
        self.assertIsNone(self.cast_library.media_content_type("pic_01.png."))
        self.assertEqual(self.cast_library.media_content_type("pic_01_hero.png"), "image/png")
        self.assertEqual(self.cast_library.media_content_type("voice_hero.wav"), "audio/wav")

    def test_import_scans_prompt_spec_remaps_mentions_and_rolls_back_on_error(self):
        self._write_file("input", "a.png", b"\x89PNG-A")
        self._write_file("input", "a.wav", b"RIFF-A")

        source_tl = {
            "bible": {
                "next": 2,
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Nova",
                        "description": "Pilot shown in @image17 speaking with @audio4.",
                        "voice": "Crisp radio tone like @audio4.",
                        "pictures": ["image17"],
                        "voice_clip": "audio4",
                        "looks": [],
                    }
                ],
            },
            "pictures": [
                {"slot": "image17", "file": {"filename": "a.png", "subfolder": "", "type": "input"}, "title": "Nova"},
            ],
            "voice_clips": [
                {"slot": "audio4", "file": {"filename": "a.wav", "subfolder": "", "type": "input"}},
            ],
            "boxes": [],
        }
        created = self.cast_library.create_asset(timeline=source_tl, entity_id="e1", path=self.db_file)
        aid = created["asset"]["id"]

        # Target timeline mentions @image17 and @audio4 only inside prompt_spec (empty raw prompt)
        target_tl = {
            "bible": {"next": 1, "entities": []},
            "pictures": [],
            "voice_clips": [],
            "boxes": [
                {
                    "id": "b1",
                    "prompt": "",
                    "prompt_spec": {
                        "subject": "Pilot matching @image17",
                        "sound": "Voice from @audio4",
                    },
                }
            ],
        }
        imported = self.cast_library.import_assets(asset_ids=[aid], timeline=target_tl, path=self.db_file)
        rec = imported["imported"][0]
        self.assertEqual(rec["pictures"], ["image18"])
        self.assertEqual(rec["voice_clip"], "audio5")
        new_ent = imported["bible"]["entities"][0]
        self.assertEqual(new_ent["description"], "Pilot shown in @image18 speaking with @audio5.")
        self.assertEqual(new_ent["voice"], "Crisp radio tone like @audio5.")

        # Verify rollback cleans up already-copied files if a later copy fails
        imports_dir = os.path.join(self.dirs["input"], self.cast_library.IMPORT_SUBFOLDER)
        before_files = set(os.listdir(imports_dir)) if os.path.isdir(imports_dir) else set()
        orig_copy = self.cast_library._copy_file_atomic
        call_count = 0

        def _fail_second(src, dst):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise OSError("Simulated disk full")
            return orig_copy(src, dst)

        self.cast_library._copy_file_atomic = _fail_second
        try:
            with self.assertRaises(OSError):
                self.cast_library.import_assets(asset_ids=[aid], timeline=target_tl, path=self.db_file)
        finally:
            self.cast_library._copy_file_atomic = orig_copy

        after_files = set(os.listdir(imports_dir)) if os.path.isdir(imports_dir) else set()
        self.assertEqual(before_files, after_files, "Failed import_assets must roll back copied files")

    def test_update_kind_away_from_character_unlinks_orphaned_voice_file(self):
        self._write_file("input", "v.wav", b"RIFF-VOICE")
        created = self.cast_library.create_asset(
            name="Speaker",
            kind="character",
            voice_clip={"filename": "v.wav", "subfolder": "", "type": "input"},
            path=self.db_file,
        )
        aid = created["asset"]["id"]
        voice_filename = created["asset"]["voice_clip"]["filename"]
        voice_path = self.cast_library.resolve_asset_media_path(aid, voice_filename, path=self.db_file)
        self.assertIsNotNone(voice_path)
        self.assertTrue(os.path.isfile(voice_path))

        updated = self.cast_library.update_asset(aid, kind="place", path=self.db_file)
        self.assertEqual(updated["asset"]["kind"], "place")
        self.assertIsNone(updated["asset"]["voice_clip"])
        self.assertFalse(os.path.exists(voice_path))

    def test_slot_scanning_covers_case_insensitive_mentions_layers_patches_plates_and_ref_descs(self):
        self._write_file("input", "p.png", b"\x89PNG-P")
        self._write_file("input", "v.wav", b"RIFF-V")
        created = self.cast_library.create_asset(
            name="Echo",
            kind="character",
            description="Uses @IMAGE17 and @Audio4 (not foo@image17 or @image17x).",
            voice="Tone from @AUDIO4",
            pictures=[{"slot": "image17", "file": {"filename": "p.png", "subfolder": "", "type": "input"}}],
            voice_clip={"slot": "audio4", "file": {"filename": "v.wav", "subfolder": "", "type": "input"}},
            path=self.db_file,
        )
        aid = created["asset"]["id"]

        target_tl = {
            "bible": {"next": 1, "entities": []},
            "pictures": [],
            "voice_clips": [],
            "plates": [{"id": "pl1", "slot": "image17"}],
            "reference_descriptions": {
                "image18": {"text": "desc", "source": "user"},
                "audio4": {"text": "voice desc", "source": "user"},
            },
            "boxes": [
                {
                    "id": "b1",
                    "prompt": "Case-insensitive @IMAGE19 and @AUDIO5; ignore email@image99 and @image99z",
                    "first": "image20",
                    "last": "@image21",
                    "plate_changes": [{"frame": 0, "slot": "image22", "revision": "pl1"}],
                    "layers": [
                        {
                            "id": "l1",
                            "first": "image23",
                            "last": "image24",
                            "prompt": "Layer uses @IMAGE25 and @Audio6",
                            "prompt_spec": {"subject": "Layer spec @image26 and @audio7"},
                        }
                    ],
                    "patches": [
                        {
                            "id": "pt1",
                            "prompt": "Patch uses @Image27 and @AUDIO8",
                            "prompt_spec": {"detail": "Patch spec @image28 and @audio9"},
                        }
                    ],
                }
            ],
        }

        imported = self.cast_library.import_assets(asset_ids=[aid], timeline=target_tl, path=self.db_file)
        rec = imported["imported"][0]
        self.assertEqual(rec["pictures"], ["image29"])
        self.assertEqual(rec["voice_clip"], "audio10")
        ent = imported["bible"]["entities"][0]
        self.assertEqual(ent["description"], "Uses @image29 and @audio10 (not foo@image17 or @image17x).")
        self.assertEqual(ent["voice"], "Tone from @audio10")


if __name__ == "__main__":
    unittest.main()
