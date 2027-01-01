"""Unit tests for workspace-persisted and built-in prompt presets (`h3_continuity.prompt_presets`)."""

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


def _load_prompt_presets_module():
    """Import studio_db and prompt_presets cleanly even without ComfyUI's folder_paths."""
    if "folder_paths" not in sys.modules:
        fake_fp = types.ModuleType("folder_paths")
        fake_fp.get_system_user_directory = lambda *a, **kw: tempfile.gettempdir()
        sys.modules["folder_paths"] = fake_fp
    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
    from h3_continuity import prompt_presets, studio_db
    return prompt_presets, studio_db


class PromptPresetsTest(unittest.TestCase):
    def setUp(self):
        self.prompt_presets, self.studio_db = _load_prompt_presets_module()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db_file = os.path.join(self.tmpdir.name, "studio.sqlite3")
        real_path = self.studio_db._canonical_path(self.db_file)
        self.studio_db._ensure_schema(self.db_file, real_path)
        self.studio_db._MIGRATED_PATHS.add(real_path)

    def test_builtin_presets_are_listed_and_read_only(self):
        listed = self.prompt_presets.list_presets(path=self.db_file)
        self.assertTrue(listed["ok"])
        self.assertGreaterEqual(listed["builtin_count"], 3)
        self.assertEqual(listed["workspace_count"], 0)
        builtin_ids = {p["id"] for p in listed["presets"]}
        self.assertIn("builtin:warm-golden-hour", builtin_ids)
        self.assertIn("builtin:crisp-studio-product", builtin_ids)
        self.assertIn("builtin:handheld-documentary", builtin_ids)
        self.assertTrue(all(p["builtin"] for p in listed["presets"]))

        with self.assertRaises(ValueError):
            self.prompt_presets.update_preset("builtin:warm-golden-hour", title="Hacked", path=self.db_file)
        with self.assertRaises(ValueError):
            self.prompt_presets.delete_preset("builtin:warm-golden-hour", path=self.db_file)
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(
                title="Custom",
                fields={"style": "35mm"},
                preset_id="builtin:fake",
                path=self.db_file,
            )

    def test_crud_persistence_search_and_scope_filtering(self):
        created = self.prompt_presets.create_preset(
            title="Desert Sunset Look",
            category="look",
            description="Warm anamorphic sunset with slow push-in",
            fields={
                "style": "35mm anamorphic film",
                "lighting": {"lighting": "Warm golden hour key", "atmosphere": "Dusty haze"},
                "camera_chain": {"movement": "Push in", "speed": "slow"},
            },
            path=self.db_file,
        )
        self.assertTrue(created["ok"])
        preset = created["preset"]
        self.assertFalse(preset["builtin"])
        pid = preset["id"]

        # Simulate fresh process / schema cache reset and verify persistence across reloads
        self.studio_db._SCHEMA_READY.clear()
        fetched = self.prompt_presets.get_preset(pid, path=self.db_file)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["title"], "Desert Sunset Look")
        self.assertEqual(fetched["fields"]["lighting"]["lighting"], "Warm golden hour key")

        # Search and scope filtering
        ws_only = self.prompt_presets.list_presets(scope="workspace", path=self.db_file)
        self.assertEqual([p["id"] for p in ws_only["presets"]], [pid])

        searched = self.prompt_presets.list_presets(q="anamorphic", path=self.db_file)
        self.assertIn(pid, [p["id"] for p in searched["presets"]])

        # Update
        updated = self.prompt_presets.update_preset(
            pid,
            title="Desert Sunset v2",
            category="lighting",
            fields={"lighting": {"lighting": "Deep amber dusk"}},
            path=self.db_file,
        )
        self.assertEqual(updated["preset"]["title"], "Desert Sunset v2")
        self.assertEqual(updated["preset"]["category"], "lighting")
        self.assertEqual(updated["preset"]["fields"], {"lighting": {"lighting": "Deep amber dusk"}})

        # Delete
        deleted = self.prompt_presets.delete_preset(pid, path=self.db_file)
        self.assertTrue(deleted["deleted"])
        self.assertIsNone(self.prompt_presets.get_preset(pid, path=self.db_file))
        with self.assertRaises(LookupError):
            self.prompt_presets.delete_preset(pid, path=self.db_file)

    def test_validation_rejects_empty_or_narrative_fields(self):
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(title="", fields={"style": "film"}, path=self.db_file)
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(title="Empty", fields={"lighting": {"lighting": "   "}}, path=self.db_file)
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(
                title="Bad group",
                fields={"action_chain": {"primary_action": "walks"}},
                path=self.db_file,
            )
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(
                title="Bad key",
                fields={"lighting": {"unknown_key": "bright"}},
                path=self.db_file,
            )
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(
                title="Bad speed",
                fields={"camera_chain": {"movement": "Push in", "speed": "turbo"}},
                path=self.db_file,
            )
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(
                title="Bad amplitude",
                fields={"camera_chain": {"movement": "Handheld", "amplitude": "huge"}},
                path=self.db_file,
            )

    def test_speed_and_amplitude_are_lowercased_and_duplicate_id_raises_conflict(self):
        created = self.prompt_presets.create_preset(
            title="Custom ID Preset",
            preset_id="custom-id-1",
            fields={"camera_chain": {"movement": "Handheld", "speed": "SLOW", "amplitude": "SMALL"}},
            path=self.db_file,
        )
        self.assertEqual(created["preset"]["fields"]["camera_chain"]["speed"], "slow")
        self.assertEqual(created["preset"]["fields"]["camera_chain"]["amplitude"], "small")

        with self.assertRaises(FileExistsError):
            self.prompt_presets.create_preset(
                title="Duplicate ID Preset",
                preset_id="custom-id-1",
                fields={"style": "Live-action"},
                path=self.db_file,
            )

    def test_builtin_presets_python_js_parity_and_lint_clean(self):
        import json
        import subprocess
        from h3_continuity import prompt_spec

        js_out = subprocess.check_output(
            [
                "node",
                "--input-type=module",
                "-e",
                "import {BUILTIN_PROMPT_PRESETS} from './web/h3c_prompt_presets.mjs'; console.log(JSON.stringify(BUILTIN_PROMPT_PRESETS));",
            ],
            cwd=str(ROOT),
            text=True,
        )
        js_presets = json.loads(js_out)
        py_presets = [
            {k: v for k, v in p.items() if k not in ("created", "updated")}
            for p in self.prompt_presets.BUILTIN_PRESETS
        ]
        self.assertEqual(py_presets, js_presets)

        for preset in self.prompt_presets.BUILTIN_PRESETS:
            spec = prompt_spec.create_empty_prompt_spec()
            shot = spec["shots"][0]
            shot["action_chain"]["primary_action"] = "A subject stands calmly in the scene."
            fields = preset["fields"]
            if "style" in fields:
                spec["style"] = fields["style"]
                shot["style"] = fields["style"]
            for section in ("composition", "camera_chain", "lighting"):
                if section in fields:
                    shot[section].update(fields[section])
            norm = prompt_spec.normalize_prompt_spec(spec)
            validated = prompt_spec.validate_prompt_spec(norm)
            self.assertEqual(validated["version"], 1)
            warnings = prompt_spec.lint_prompt_spec(validated)
            self.assertEqual(warnings, [], f"Built-in preset {preset['id']} triggered lint warnings: {warnings}")

    def test_schema_migration_adds_moodboard_columns_to_legacy_db(self):
        import sqlite3

        legacy_db = os.path.join(self.tmpdir.name, "legacy_presets.sqlite3")
        conn = sqlite3.connect(legacy_db)
        conn.execute(
            """
            CREATE TABLE prompt_presets (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'look',
                description TEXT NOT NULL DEFAULT '',
                fields_json TEXT NOT NULL,
                created REAL NOT NULL,
                updated REAL NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO prompt_presets (id, title, category, description, fields_json, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("legacy_1", "Old Text Preset", "look", "text only", '{"style": "Live-action"}', 1.0, 2.0),
        )
        conn.commit()
        conn.close()

        real_path = self.studio_db._canonical_path(legacy_db)
        self.studio_db._SCHEMA_READY.discard(real_path)
        self.studio_db._ensure_schema(legacy_db, real_path)
        self.studio_db._MIGRATED_PATHS.add(real_path)

        loaded = self.prompt_presets.get_preset("legacy_1", path=legacy_db)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["title"], "Old Text Preset")
        self.assertEqual(loaded["fields"], {"style": "Live-action"})
        self.assertEqual(loaded["style_images"], [])
        self.assertEqual(loaded["clip_loras"], [])

    def test_moodboard_style_images_containment_survival_apply_and_delete(self):
        import folder_paths

        input_dir = os.path.join(self.tmpdir.name, "comfy_input")
        os.makedirs(input_dir, exist_ok=True)
        src_img = os.path.join(input_dir, "sunset_ref.png")
        with open(src_img, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\nfake-png-bytes")
        bad_file = os.path.join(input_dir, "evil.svg")
        with open(bad_file, "w", encoding="utf-8") as fh:
            fh.write("<svg></svg>")

        orig_get_input = getattr(folder_paths, "get_input_directory", None)
        orig_get_dir = getattr(folder_paths, "get_directory_by_type", None)
        orig_get_list = getattr(folder_paths, "get_filename_list", None)

        folder_paths.get_input_directory = lambda: input_dir
        folder_paths.get_directory_by_type = lambda t: input_dir if t == "input" else self.tmpdir.name
        folder_paths.get_filename_list = lambda kind: ["installed_look.safetensors"] if kind == "loras" else []

        def _restore():
            if orig_get_input is not None:
                folder_paths.get_input_directory = orig_get_input
            if orig_get_dir is not None:
                folder_paths.get_directory_by_type = orig_get_dir
            if orig_get_list is not None:
                folder_paths.get_filename_list = orig_get_list

        self.addCleanup(_restore)

        # Rejects disallowed image extension (.svg)
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(
                title="Bad Image",
                style_images=[{"file": {"filename": "evil.svg", "subfolder": "", "type": "input"}}],
                path=self.db_file,
            )

        # Rejects > 16 style images
        with self.assertRaises(ValueError):
            self.prompt_presets.create_preset(
                title="Too Many",
                style_images=[{"file": {"filename": "sunset_ref.png", "subfolder": "", "type": "input"}}] * 17,
                path=self.db_file,
            )

        # Create complete moodboard (text + style image + clip LoRAs including one missing locally)
        created = self.prompt_presets.create_preset(
            title="Golden Moodboard",
            fields={"style": "Warm cinema grade matching @image17", "lighting": {"lighting": "Golden hour key"}},
            style_images=[
                {
                    "file": {"filename": "sunset_ref.png", "subfolder": "", "type": "input"},
                    "title": "Sunset Frame",
                    "slot_hint": "image17",
                }
            ],
            clip_loras=[
                {"name": "installed_look.safetensors", "strength_model": 0.8, "enabled": True},
                {"name": "missing_grade.safetensors", "strength_model": 0.6, "strength_clip": 0.5, "enabled": True},
            ],
            path=self.db_file,
        )
        preset = created["preset"]
        pid = preset["id"]
        self.assertEqual(len(preset["style_images"]), 1)
        stored_name = preset["style_images"][0]["filename"]
        self.assertEqual(preset["style_images"][0]["media_url"], f"/h3c/prompt-presets/{pid}/media/{stored_name}")
        self.assertEqual(len(preset["clip_loras"]), 2)

        # Strict containment checks on media serving helper
        self.assertIsNotNone(self.prompt_presets.resolve_preset_media_path(pid, stored_name, path=self.db_file))
        self.assertIsNone(self.prompt_presets.resolve_preset_media_path(pid, "../sunset_ref.png", path=self.db_file))
        self.assertIsNone(self.prompt_presets.resolve_preset_media_path(pid, "evil.svg", path=self.db_file))
        self.assertEqual(self.prompt_presets.media_content_type(stored_name), "image/png")
        self.assertIsNone(self.prompt_presets.media_content_type("evil.svg"))

        # Delete source image (simulating deleting source project) -> workspace copy survives!
        os.unlink(src_img)
        self.assertIsNotNone(self.prompt_presets.resolve_preset_media_path(pid, stored_name, path=self.db_file))

        # Apply moodboard to a new timeline that already uses image17 -> allocates image18 without collision
        from h3_continuity import prompt_spec

        spec = prompt_spec.create_empty_prompt_spec()
        spec["shots"][0]["subject_state"]["summary"] = "Mara holding a brass lantern"
        spec["shots"][0]["action_chain"]["primary_action"] = "Mara steps onto the balcony."
        spec["shots"][0]["dialogue"] = [
            {"speakers": ["S1"], "identity": "Mara", "language": "English", "text": "Look at the sky.", "delivery": "softly"}
        ]
        timeline = {
            "pictures": [
                {"slot": "image17", "file": {"filename": "existing.png", "subfolder": "", "type": "input"}, "title": "Existing"}
            ],
            "boxes": [
                {"id": "b1", "prompt_spec": spec, "prompt": prompt_spec.compile_prompt_spec(spec)},
                {"id": "b2", "prompt": "Untouched clip"},
            ],
        }
        applied = self.prompt_presets.apply_preset(
            preset_id=pid,
            timeline=timeline,
            box_ids=["b1"],
            path=self.db_file,
        )
        self.assertTrue(applied["ok"])
        self.assertEqual(applied["assigned_slots"], ["image18"])
        self.assertEqual(applied["slot_remap"], {"image17": "image18"})
        self.assertEqual(applied["missing_loras"], ["missing_grade.safetensors"])
        self.assertEqual(applied["applied_box_ids"], ["b1"])

        # Imported file exists in ComfyUI input/h3c_preset_imports/
        imported_desc = applied["imported_pictures"][0]["file"]
        imported_path = os.path.join(input_dir, imported_desc["subfolder"], imported_desc["filename"])
        self.assertTrue(os.path.isfile(imported_path))

        # Box 1 updated look fields (with @image17 remapped to @image18) and LoRAs, preserving narrative fields
        b1 = applied["timeline"]["boxes"][0]
        self.assertIn("@image18", b1["prompt_spec"]["shots"][0]["style"])
        self.assertEqual(b1["prompt_spec"]["shots"][0]["lighting"]["lighting"], "Golden hour key")
        self.assertEqual(b1["prompt_spec"]["shots"][0]["subject_state"]["summary"], "Mara holding a brass lantern")
        self.assertEqual(b1["prompt_spec"]["shots"][0]["action_chain"]["primary_action"], "Mara steps onto the balcony.")
        self.assertEqual(b1["prompt_spec"]["shots"][0]["dialogue"][0]["text"], "Look at the sky.")
        self.assertEqual(len(b1["lora_overrides"]), 2)
        # Box 2 untouched
        self.assertEqual(applied["timeline"]["boxes"][1]["prompt"], "Untouched clip")

        # Deleting the moodboard removes workspace media folder without affecting already-imported project copy
        media_dir = self.prompt_presets._preset_media_dir(pid, path=self.db_file)
        self.assertTrue(os.path.isdir(media_dir))
        self.prompt_presets.delete_preset(pid, path=self.db_file)
        self.assertFalse(os.path.exists(media_dir))
        self.assertTrue(os.path.isfile(imported_path))

    def test_invalid_update_fields_and_invalid_apply_box_ids_leave_directories_unchanged(self):
        import folder_paths
        from unittest import mock

        input_dir = os.path.join(self.tmpdir.name, "comfy_input_rollback")
        os.makedirs(input_dir, exist_ok=True)
        img_a = os.path.join(input_dir, "ref_a.png")
        img_b = os.path.join(input_dir, "ref_b.png")
        for img_path, payload in ((img_a, b"\x89PNG\r\n\x1a\nA"), (img_b, b"\x89PNG\r\n\x1a\nB")):
            with open(img_path, "wb") as fh:
                fh.write(payload)

        orig_get_input = getattr(folder_paths, "get_input_directory", None)
        orig_get_dir = getattr(folder_paths, "get_directory_by_type", None)
        orig_get_list = getattr(folder_paths, "get_filename_list", None)

        folder_paths.get_input_directory = lambda: input_dir
        folder_paths.get_directory_by_type = lambda t: input_dir if t == "input" else self.tmpdir.name
        folder_paths.get_filename_list = lambda kind: []

        def _restore():
            if orig_get_input is not None:
                folder_paths.get_input_directory = orig_get_input
            if orig_get_dir is not None:
                folder_paths.get_directory_by_type = orig_get_dir
            if orig_get_list is not None:
                folder_paths.get_filename_list = orig_get_list

        self.addCleanup(_restore)

        # 1. Text-only preset (no preset media dir yet): invalid update fields with style_images leaves media root unchanged
        text_preset = self.prompt_presets.create_preset(
            title="Text Only",
            fields={"style": "35mm"},
            path=self.db_file,
        )["preset"]
        text_media_dir = self.prompt_presets._preset_media_dir(text_preset["id"], path=self.db_file)
        self.assertFalse(os.path.exists(text_media_dir))

        with self.assertRaises(ValueError):
            self.prompt_presets.update_preset(
                text_preset["id"],
                fields={"action_chain": {"primary_action": "narrative not allowed"}},
                style_images=[{"file": {"filename": "ref_a.png", "subfolder": "", "type": "input"}}],
                path=self.db_file,
            )
        self.assertFalse(os.path.exists(text_media_dir))

        # 2. Moodboard with existing image: invalid update fields with new style_images leaves media dir unchanged
        moodboard = self.prompt_presets.create_preset(
            title="Visual Board",
            fields={"style": "Anamorphic"},
            style_images=[{"file": {"filename": "ref_a.png", "subfolder": "", "type": "input"}, "title": "Ref A"}],
            path=self.db_file,
        )["preset"]
        pid = moodboard["id"]
        media_dir = self.prompt_presets._preset_media_dir(pid, path=self.db_file)
        before_media_files = sorted(os.listdir(media_dir))
        self.assertEqual(len(before_media_files), 1)

        with self.assertRaises(ValueError):
            self.prompt_presets.update_preset(
                pid,
                fields={"camera_chain": {"movement": "Push in", "speed": "warp-speed"}},
                style_images=[{"file": {"filename": "ref_b.png", "subfolder": "", "type": "input"}, "title": "Ref B"}],
                path=self.db_file,
            )
        self.assertEqual(sorted(os.listdir(media_dir)), before_media_files)

        # Also verify post-copy failure in update_preset rolls back newly written files
        with mock.patch.object(self.studio_db, "prompt_preset_update", side_effect=RuntimeError("db failure")):
            with self.assertRaises(RuntimeError):
                self.prompt_presets.update_preset(
                    pid,
                    fields={"style": "Valid Updated Style"},
                    style_images=[{"file": {"filename": "ref_b.png", "subfolder": "", "type": "input"}, "title": "Ref B"}],
                    path=self.db_file,
                )
        self.assertEqual(sorted(os.listdir(media_dir)), before_media_files)

        # 3. apply_preset with invalid box_ids leaves ComfyUI input/h3c_preset_imports directory unchanged
        import_dir = os.path.join(input_dir, self.prompt_presets.IMPORT_SUBFOLDER)
        self.assertFalse(os.path.exists(import_dir))
        timeline = {"pictures": [], "boxes": [{"id": "b1", "prompt": "A calm scene."}]}

        for bad_box_ids in ("b1", [""], ["   "], [123]):
            with self.assertRaises(ValueError):
                self.prompt_presets.apply_preset(
                    preset_id=pid,
                    timeline=timeline,
                    box_ids=bad_box_ids,
                    path=self.db_file,
                )
            self.assertFalse(os.path.exists(import_dir))

        # When import_dir already exists with prior files, invalid box_ids and post-copy errors leave its contents unchanged
        os.makedirs(import_dir, exist_ok=True)
        sentinel = os.path.join(import_dir, "existing_import.png")
        with open(sentinel, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\nS")
        before_import_files = sorted(os.listdir(import_dir))

        with self.assertRaises(ValueError):
            self.prompt_presets.apply_preset(
                preset_id=pid,
                timeline=timeline,
                box_ids=[""],
                path=self.db_file,
            )
        self.assertEqual(sorted(os.listdir(import_dir)), before_import_files)

        with mock.patch.object(self.prompt_presets, "_apply_fields_to_legacy_prompt_text", side_effect=RuntimeError("apply failure")):
            with self.assertRaises(RuntimeError):
                self.prompt_presets.apply_preset(
                    preset_id=pid,
                    timeline=timeline,
                    box_ids=["b1"],
                    path=self.db_file,
                )
        self.assertEqual(sorted(os.listdir(import_dir)), before_import_files)


if __name__ == "__main__":
    unittest.main()
