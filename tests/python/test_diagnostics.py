"""Unit tests for redacted diagnostics bundle collection and HTTP route."""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import os
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from h3_continuity import diagnostics


def _ensure_bare_stubs():
    """Install minimal stubs for ComfyUI-only modules when running outside ComfyUI."""
    installed: list[str] = []
    if "folder_paths" not in sys.modules:
        fp = types.ModuleType("folder_paths")
        fp.get_system_user_directory = lambda name="system": tempfile.gettempdir()
        fp.get_input_directory = lambda: tempfile.gettempdir()
        fp.get_output_directory = lambda: tempfile.gettempdir()
        fp.get_temp_directory = lambda: tempfile.gettempdir()
        fp.get_filename_list = lambda kind: []
        sys.modules["folder_paths"] = fp
        installed.append("folder_paths")

    if "av" not in sys.modules:
        sys.modules["av"] = types.ModuleType("av")
        installed.append("av")

    if "aiohttp" not in sys.modules:
        aiohttp_mod = types.ModuleType("aiohttp")
        web_mod = types.ModuleType("aiohttp.web")

        class _FakeResponse:
            def __init__(self, *, body=None, text=None, status=200, content_type="application/octet-stream", charset=None, headers=None):
                self.body = body
                self.text = text
                self.status = status
                self.content_type = content_type
                self.charset = charset
                self.headers = dict(headers or {})

        def _json_response(data, *, status=200, headers=None, **_kwargs):
            return _FakeResponse(
                body=json.dumps(data).encode("utf-8"),
                text=json.dumps(data),
                status=status,
                content_type="application/json",
                headers=headers,
            )

        web_mod.Response = _FakeResponse
        web_mod.json_response = _json_response
        aiohttp_mod.web = web_mod
        sys.modules["aiohttp"] = aiohttp_mod
        sys.modules["aiohttp.web"] = web_mod
        installed.extend(["aiohttp", "aiohttp.web"])

    return installed


class RedactionTest(unittest.TestCase):
    def test_redact_text_strips_api_keys_bearer_tokens_paths_and_prompts(self):
        raw = (
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secret "
            "key=sk-proj-1234567890abcdef1234567890 "
            "api_key=my_secret_value "
            "unix=/Users/alice/ComfyUI/user/h3c_projects/studio.sqlite3 "
            "win=C:\\Users\\alice\\ComfyUI\\models\\lora.safetensors "
            'prompt="A secret cinematic shot of a dragon" '
            "route=/h3c/diagnostics/bundle"
        )
        redacted = diagnostics.redact_text(raw)

        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", redacted)
        self.assertNotIn("sk-proj-1234567890abcdef1234567890", redacted)
        self.assertNotIn("my_secret_value", redacted)
        self.assertNotIn("/Users/alice/ComfyUI", redacted)
        self.assertNotIn("C:\\Users\\alice\\ComfyUI", redacted)
        self.assertNotIn("A secret cinematic shot of a dragon", redacted)

        self.assertIn("Bearer [REDACTED]", redacted)
        self.assertIn("[REDACTED_KEY]", redacted)
        self.assertIn("[REDACTED_PATH]", redacted)
        self.assertIn("[REDACTED_PROMPT]", redacted)
        # API route paths must remain intact for troubleshooting
        self.assertIn("/h3c/diagnostics/bundle", redacted)

    def test_redact_value_redacts_nested_prompt_secret_and_path_keys(self):
        payload = {
            "ok": True,
            "api_key": "sk-ant-supersecretkey1234567890",
            "nested": {
                "prompt": "Secret hero monologue in the rain",
                "negative_prompt": "blurry, ugly",
                "db_path": "/home/bob/comfy/studio.sqlite3",
                "safe_count": 4,
            },
            "items": [
                {"dialogue": "Never leak this line", "note": "Failed reading /tmp/secret/file.mp4"},
            ],
        }
        redacted = diagnostics.redact_value(payload)
        self.assertEqual(redacted["api_key"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["prompt"], "[REDACTED_PROMPT]")
        self.assertEqual(redacted["nested"]["negative_prompt"], "[REDACTED_PROMPT]")
        self.assertEqual(redacted["nested"]["db_path"], "[REDACTED_PATH]")
        self.assertEqual(redacted["nested"]["safe_count"], 4)
        self.assertEqual(redacted["items"][0]["dialogue"], "[REDACTED_PROMPT]")
        self.assertNotIn("/tmp/secret/file.mp4", redacted["items"][0]["note"])
        self.assertIn("[REDACTED_PATH]", redacted["items"][0]["note"])


class RingBufferHandlerTest(unittest.TestCase):
    def test_ring_buffer_caps_records_and_filters_levels(self):
        handler = diagnostics.DiagnosticsLogHandler(max_records=3, level=logging.WARNING)
        test_logger = logging.getLogger("h3_continuity.test_ring_cap")
        test_logger.setLevel(logging.DEBUG)
        test_logger.propagate = False
        test_logger.addHandler(handler)
        try:
            test_logger.info("info should be ignored")
            for idx in range(5):
                test_logger.warning("warn %d path=/Users/bob/file_%d.mp4", idx, idx)
            snap = handler.snapshot()
            self.assertEqual(len(snap), 3)
            self.assertIn("warn 2", snap[0]["message"])
            self.assertIn("warn 4", snap[-1]["message"])
            self.assertNotIn("/Users/bob/", snap[-1]["message"])
            self.assertIn("[REDACTED_PATH]", snap[-1]["message"])
        finally:
            test_logger.removeHandler(handler)

    def test_ring_buffer_is_thread_safe(self):
        handler = diagnostics.DiagnosticsLogHandler(max_records=50, level=logging.WARNING)
        test_logger = logging.getLogger("h3_continuity.test_ring_threads")
        test_logger.setLevel(logging.WARNING)
        test_logger.propagate = False
        test_logger.addHandler(handler)
        try:
            def _worker(tid: int):
                for i in range(40):
                    test_logger.error("thread=%d msg=%d", tid, i)

            threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            snap = handler.snapshot()
            self.assertEqual(len(snap), 50)
        finally:
            test_logger.removeHandler(handler)

    def test_install_log_handler_is_idempotent(self):
        h1 = diagnostics.install_log_handler("h3_continuity.test_idempotent")
        h2 = diagnostics.install_log_handler("h3_continuity.test_idempotent")
        self.assertIs(h1, h2)
        target = logging.getLogger("h3_continuity.test_idempotent")
        self.assertEqual(target.handlers.count(h1), 1)
        target.removeHandler(h1)


class DiagnosticsCollectionTest(unittest.TestCase):
    def setUp(self):
        self._installed = _ensure_bare_stubs()
        self.studio_db = importlib.import_module("h3_continuity.studio_db")

    def test_version_probing_falls_back_to_unavailable(self):
        with mock.patch.dict(
            sys.modules,
            {"torch": None, "av": None, "comfyui_version": None, "comfy.version": None, "comfy": None},
        ):
            versions = diagnostics._probe_versions()
        self.assertTrue(versions["python"])
        self.assertEqual(versions["torch"], "unavailable")
        self.assertEqual(versions["cuda"], "unavailable")
        self.assertFalse(versions["cuda_available"])
        self.assertEqual(versions["av"], "unavailable")
        self.assertEqual(versions["comfyui"], "unavailable")

    def test_sqlite_health_and_sanitized_project_summary(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = os.path.join(tmpdir, "studio.sqlite3")
            conn = sqlite3.connect(db_file)
            try:
                conn.executescript(
                    """
                    PRAGMA user_version = 1;
                    CREATE TABLE projects (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        sequence TEXT NOT NULL,
                        revision INTEGER NOT NULL DEFAULT 1,
                        disk_sig TEXT NOT NULL DEFAULT '',
                        box_count INTEGER NOT NULL DEFAULT 0,
                        duration_s REAL NOT NULL DEFAULT 0.0,
                        checkpoint_name TEXT NOT NULL DEFAULT '',
                        timeline_json TEXT NOT NULL DEFAULT '{}',
                        story_settings_json TEXT NOT NULL DEFAULT '{}',
                        workflow_snapshot_json TEXT,
                        created REAL NOT NULL,
                        updated REAL NOT NULL
                    );
                    CREATE TABLE project_checkpoints (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL,
                        name TEXT NOT NULL,
                        sequence TEXT NOT NULL,
                        timeline_json TEXT NOT NULL,
                        active_takes_json TEXT NOT NULL DEFAULT '{}',
                        created REAL NOT NULL
                    );
                    """
                )
                timeline = {
                    "version": 1,
                    "requires": ["clip-edits-1"],
                    "boxes": [
                        {"id": "b1", "frames": 48, "prompt": "TOP SECRET PROMPT TEXT"},
                        {"id": "b2", "frames": 48, "prompt": "ANOTHER SECRET PROMPT"},
                    ],
                    "bridges": [{"id": "br1"}],
                    "tracks": [{"id": "t1"}],
                    "story": {"premise": "SECRET STORY PREMISE"},
                }
                conn.execute(
                    "INSERT INTO projects (id, title, sequence, revision, box_count, duration_s, timeline_json, created, updated) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("proj_abc", "My Secret Film Title", "seq1", 7, 2, 4.0, json.dumps(timeline), 100.0, 200.0),
                )
                conn.execute(
                    "INSERT INTO project_checkpoints (id, project_id, name, sequence, timeline_json, created) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    ("cp1", "proj_abc", "v1", "seq1", "{}", 150.0),
                )
                conn.commit()
            finally:
                conn.close()

            with mock.patch.object(self.studio_db, "db_path", return_value=db_file):
                bundle = diagnostics.collect_diagnostics_bundle(project_id="proj_abc")

            self.assertEqual(bundle["schema"], diagnostics.SCHEMA)
            self.assertEqual(bundle["sqlite"]["status"], "ok")
            self.assertEqual(bundle["sqlite"]["user_version"], 1)
            self.assertEqual(bundle["sqlite"]["integrity_check"], "ok")
            self.assertEqual(bundle["sqlite"]["db_filename"], "studio.sqlite3")

            project = bundle["project"]
            self.assertEqual(project["id"], "proj_abc")
            self.assertEqual(project["status"], "ok")
            self.assertEqual(project["revision"], 7)
            self.assertEqual(project["checkpoint_count"], 1)
            self.assertEqual(project["structure"]["box_count"], 2)
            self.assertEqual(project["structure"]["bridge_count"], 1)
            self.assertEqual(project["structure"]["audio_track_count"], 1)
            self.assertTrue(project["structure"]["has_story"])

            serialized = json.dumps(bundle)
            self.assertNotIn("TOP SECRET PROMPT TEXT", serialized)
            self.assertNotIn("ANOTHER SECRET PROMPT", serialized)
            self.assertNotIn("SECRET STORY PREMISE", serialized)
            self.assertNotIn("My Secret Film Title", serialized)
            self.assertNotIn(tmpdir, serialized)

    def test_sqlite_health_handles_corrupt_and_missing_database(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_file = os.path.join(tmpdir, "missing.sqlite3")
            with mock.patch.object(self.studio_db, "db_path", return_value=missing_file):
                missing_bundle = diagnostics.collect_diagnostics_bundle()
            self.assertEqual(missing_bundle["sqlite"]["status"], "missing")
            self.assertFalse(missing_bundle["sqlite"]["exists"])

            corrupt_file = os.path.join(tmpdir, "studio.sqlite3")
            with open(corrupt_file, "wb") as handle:
                handle.write(b"this is definitely not a valid sqlite database file!")

            with mock.patch.object(self.studio_db, "db_path", return_value=corrupt_file):
                corrupt_bundle = diagnostics.collect_diagnostics_bundle(project_id="proj_corrupt")
            self.assertEqual(corrupt_bundle["sqlite"]["status"], "error")
            self.assertEqual(corrupt_bundle["sqlite"]["error_code"], "storage_corrupt")
            self.assertEqual(corrupt_bundle["project"]["status"], "error")
            self.assertEqual(corrupt_bundle["project"]["error_code"], "storage_corrupt")

    def test_sqlite_health_handles_os_error_gracefully(self):
        with mock.patch.object(self.studio_db, "db_path", side_effect=OSError("Permission denied on /Users/alice/db")):
            bundle = diagnostics.collect_diagnostics_bundle()
        self.assertEqual(bundle["sqlite"]["status"], "error")
        self.assertEqual(bundle["sqlite"]["error_code"], "storage_io_error")
        self.assertNotIn("/Users/alice/db", json.dumps(bundle))


class DiagnosticsRouteTest(unittest.TestCase):
    def test_diagnostics_bundle_route_returns_attachment_and_no_store(self):
        preexisting = set(sys.modules.keys())
        _ensure_bare_stubs()
        # Stub sibling modules imported at top level of routes.py when running outside ComfyUI.
        try:
            routes = importlib.import_module("h3_continuity.routes")
        except Exception:
            if "h3_continuity.timeline_api" not in sys.modules:
                ta_pkg = types.ModuleType("h3_continuity.timeline_api")
                ta_pkg.__path__ = []
                sys.modules["h3_continuity.timeline_api"] = ta_pkg
            if "h3_continuity.timeline_api.contracts" not in sys.modules:
                contracts_mod = types.ModuleType("h3_continuity.timeline_api.contracts")

                class _APIError(Exception):
                    pass

                contracts_mod.APIError = _APIError
                sys.modules["h3_continuity.timeline_api.contracts"] = contracts_mod

            for mod_name in (
                "h3_continuity.audio_tracks",
                "h3_continuity.dataset_export",
                "h3_continuity.field_assist",
                "h3_continuity.imported_videos",
                "h3_continuity.library_service",
                "h3_continuity.llm",
                "h3_continuity.nodes",
                "h3_continuity.project_store",
                "h3_continuity.prompt_fields",
                "h3_continuity.prompt_presets",
                "h3_continuity.prompt_spec",
                "h3_continuity.reference_assets",
                "h3_continuity.refmods",
                "h3_continuity.still_prompt_preparation",
                "h3_continuity.stills",
                "h3_continuity.store",
                "h3_continuity.story_backend",
                "h3_continuity.story_bible",
                "h3_continuity.story_keys",
                "h3_continuity.story_templates",
                "h3_continuity.story_vram",
                "h3_continuity.story_writer",
                "h3_continuity.studio_batches",
                "h3_continuity.takes",
                "h3_continuity.timeline_prepare",
                "h3_continuity.visual_boxes",
                "h3_continuity.weights_manifest",
            ):
                if mod_name not in sys.modules:
                    sys.modules[mod_name] = types.ModuleType(mod_name)
            sys.modules.pop("h3_continuity.routes", None)
            routes = importlib.import_module("h3_continuity.routes")

        fake_req = types.SimpleNamespace(query={"project_id": "proj_123"})
        fake_bundle = {
            "schema": diagnostics.SCHEMA,
            "generated_at": "2026-12-29T16:30:00+00:00",
            "versions": {"python": "3.12.0"},
            "delivery_capabilities": {"available": False},
            "sqlite": {"status": "ok"},
            "project": {"id": "proj_123", "status": "ok"},
            "recent_logs": [],
        }
        try:
            with mock.patch.object(diagnostics, "collect_diagnostics_bundle", return_value=fake_bundle) as collect_mock:
                resp = asyncio.run(routes.diagnostics_bundle(fake_req))
            collect_mock.assert_called_once_with("proj_123")
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.content_type, "application/json")
            self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
            self.assertIn('attachment; filename="h3c-diagnostics-20261229T163000Z.json"', resp.headers.get("Content-Disposition", ""))
            parsed = json.loads(resp.body.decode("utf-8"))
            self.assertEqual(parsed["schema"], diagnostics.SCHEMA)
            self.assertEqual(parsed["project"]["id"], "proj_123")
        finally:
            for name in list(sys.modules.keys()):
                if name not in preexisting:
                    sys.modules.pop(name, None)


if __name__ == "__main__":
    unittest.main()
