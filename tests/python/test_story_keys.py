"""Unit and permission regression tests for h3_continuity.story_keys."""

import json
import os
import stat
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

if "folder_paths" not in sys.modules:
    try:
        import folder_paths  # noqa: F401
    except ImportError:
        _stub = types.ModuleType("folder_paths")
        _stub.get_system_user_directory = lambda name="system": name
        sys.modules["folder_paths"] = _stub

import folder_paths  # noqa: E402
from h3_continuity import story_keys  # noqa: E402


class StoryKeysPermissionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-story-keys-")
        self.addCleanup(self.tmp.cleanup)
        self.system_dir = Path(self.tmp.name) / "__system"
        self.system_dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.system_dir / name),
        ).start()

    def _key_paths(self):
        key_dir = self.system_dir / story_keys.FOLDER
        key_file = key_dir / "keys.json"
        return key_dir, key_file

    @unittest.skipUnless(os.name == "posix", "POSIX file permission check")
    def test_save_enforces_owner_only_permissions_under_standard_umask(self):
        old_umask = os.umask(0o022)
        try:
            hosts = story_keys.save("https://example.invalid", "h3c-audit-marker-key")
        finally:
            os.umask(old_umask)

        self.assertEqual(hosts, ["example.invalid"])
        self.assertEqual(story_keys.hosts(), ["example.invalid"])
        self.assertEqual(story_keys.key_for("https://example.invalid"), "h3c-audit-marker-key")

        key_dir, key_file = self._key_paths()
        self.assertTrue(key_dir.is_dir())
        self.assertTrue(key_file.is_file())
        self.assertFalse((key_dir / "keys.json.tmp").exists())

        dir_mode = stat.S_IMODE(os.stat(key_dir).st_mode)
        file_mode = stat.S_IMODE(os.stat(key_file).st_mode)
        self.assertEqual(dir_mode & 0o077, 0, f"permissive dir mode: {oct(dir_mode)}")
        self.assertEqual(file_mode & 0o077, 0, f"permissive file mode: {oct(file_mode)}")
        self.assertEqual(dir_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

        # Deleting a key with an empty string keeps owner-only permissions.
        old_umask = os.umask(0o022)
        try:
            hosts_after_clear = story_keys.save("https://example.invalid", "")
        finally:
            os.umask(old_umask)

        self.assertEqual(hosts_after_clear, [])
        self.assertIsNone(story_keys.key_for("https://example.invalid"))
        self.assertEqual(stat.S_IMODE(os.stat(key_file).st_mode), 0o600)

    @unittest.skipUnless(os.name == "posix", "POSIX file permission check")
    def test_save_tightens_preexisting_permissive_directory_and_files(self):
        key_dir, key_file = self._key_paths()
        tmp_file = key_dir / "keys.json.tmp"
        key_dir.mkdir(parents=True, exist_ok=True)
        key_file.write_text(json.dumps({"old.invalid": "old-key"}), encoding="utf-8")
        tmp_file.write_text("stale", encoding="utf-8")
        os.chmod(key_dir, 0o755)
        os.chmod(key_file, 0o644)
        os.chmod(tmp_file, 0o644)

        old_umask = os.umask(0o022)
        try:
            hosts = story_keys.save("https://example.invalid", "h3c-audit-marker-key")
        finally:
            os.umask(old_umask)

        self.assertEqual(hosts, ["example.invalid", "old.invalid"])
        self.assertFalse(tmp_file.exists())
        dir_mode = stat.S_IMODE(os.stat(key_dir).st_mode)
        file_mode = stat.S_IMODE(os.stat(key_file).st_mode)
        self.assertEqual(dir_mode & 0o077, 0, f"permissive dir mode: {oct(dir_mode)}")
        self.assertEqual(file_mode & 0o077, 0, f"permissive file mode: {oct(file_mode)}")
        self.assertEqual(dir_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

    def test_save_cleans_up_temp_file_on_write_failure(self):
        story_keys.save("https://keep.invalid", "existing-key")
        key_dir, key_file = self._key_paths()
        tmp_file = key_dir / "keys.json.tmp"

        with mock.patch.object(json, "dump", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                story_keys.save("https://example.invalid", "new-key")

        self.assertFalse(tmp_file.exists())
        self.assertEqual(story_keys.key_for("https://keep.invalid"), "existing-key")
        self.assertIsNone(story_keys.key_for("https://example.invalid"))

    def test_save_skips_posix_chmod_on_non_posix_platforms(self):
        with mock.patch.object(story_keys.os, "name", "nt"), \
                mock.patch.object(story_keys.os, "chmod", side_effect=AssertionError("chmod must not run on non-POSIX")):
            hosts = story_keys.save("https://example.invalid", "windows-compat-key")

        self.assertEqual(hosts, ["example.invalid"])
        self.assertEqual(story_keys.key_for("https://example.invalid"), "windows-compat-key")


if __name__ == "__main__":
    unittest.main()
