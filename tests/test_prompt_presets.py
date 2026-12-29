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


if __name__ == "__main__":
    unittest.main()
