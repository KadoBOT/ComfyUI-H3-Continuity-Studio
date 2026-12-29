"""Unit tests for centralized SQLite error classification in studio_db and routes.py."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


def _ensure_stub_modules():
    """Install minimal stubs for ComfyUI-only dependencies when running outside ComfyUI."""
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

    if "yaml" not in sys.modules:
        try:
            importlib.import_module("yaml")
        except ModuleNotFoundError:
            sys.modules["yaml"] = types.ModuleType("yaml")
            installed.append("yaml")

    if "aiohttp" not in sys.modules:
        aiohttp_mod = types.ModuleType("aiohttp")
        web_mod = types.ModuleType("aiohttp.web")

        class _FakeResponse:
            def __init__(self, data, status=200, headers=None):
                self._data = data
                self.status = status
                self.headers = dict(headers or {})
                self.text = json.dumps(data)
                self.content_type = "application/json"

        def _json_response(data, *, status=200, headers=None, **_kwargs):
            return _FakeResponse(data, status=status, headers=headers)

        web_mod.Response = _FakeResponse
        web_mod.json_response = _json_response
        aiohttp_mod.web = web_mod
        sys.modules["aiohttp"] = aiohttp_mod
        sys.modules["aiohttp.web"] = web_mod
        installed.extend(["aiohttp", "aiohttp.web"])

    return installed


class _FakeRequest:
    def __init__(self, *, query=None, match_info=None, body=None):
        self.query = dict(query or {})
        self.match_info = dict(match_info or {})
        self._body = body

    async def json(self):
        return self._body


class _RouteImportContext:
    """Safely load h3_continuity.studio_db and h3_continuity.routes without ComfyUI."""

    def __init__(self):
        self._stubs = []
        self._route_stubs = []
        self._preexisting_modules = set()

    def __enter__(self):
        self._preexisting_modules = set(sys.modules.keys())
        self._stubs = _ensure_stub_modules()
        # Stub heavy submodules of h3_continuity that routes.py imports at top level
        # if they aren't already importable in a bare Python environment.
        self.studio_db = importlib.import_module("h3_continuity.studio_db")
        try:
            self.routes = importlib.import_module("h3_continuity.routes")
        except Exception:
            # Stub transitive ComfyUI-only sibling modules so routes.py can be imported cleanly.
            stub_names = [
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
                "h3_continuity.timeline_api",
                "h3_continuity.timeline_api.contracts",
            ]
            for name in stub_names:
                if name not in sys.modules:
                    mod = types.ModuleType(name)
                    if name.endswith(".contracts"):
                        class APIError(Exception):
                            pass
                        mod.APIError = APIError
                    elif name.endswith(".project_store"):
                        mod.migrate_h3c_projects_if_needed = lambda *_a, **_kw: 0
                        mod.projects_root = lambda: tempfile.gettempdir()
                    elif name.endswith(".llm"):
                        class ChatError(Exception):
                            pass
                        mod.ChatError = ChatError
                    elif name.endswith(".studio_batches"):
                        class BatchError(Exception):
                            status = 400
                            code = "invalid_batch"
                            details = None
                        mod.BatchError = BatchError
                        mod._normalize_request_key = lambda v: v
                    sys.modules[name] = mod
                    self._route_stubs.append(name)
            # Clear partially-imported routes module if any
            sys.modules.pop("h3_continuity.routes", None)
            self.routes = importlib.import_module("h3_continuity.routes")
        self.agent_routes = importlib.import_module("h3_continuity.agent_api.routes")
        return self

    def __exit__(self, *_exc):
        for name in reversed(self._route_stubs):
            sys.modules.pop(name, None)
        if self._route_stubs or self._stubs:
            # Evict any h3_continuity.* modules imported while stubs were active so
            # subsequent tests never inherit modules bound to popped stub objects.
            for name in list(sys.modules.keys()):
                if name not in self._preexisting_modules and (
                    name == "h3_continuity" or name.startswith("h3_continuity.")
                ):
                    sys.modules.pop(name, None)
        for name in reversed(self._stubs):
            sys.modules.pop(name, None)


def _response_json(resp):
    if hasattr(resp, "text") and isinstance(resp.text, str):
        return json.loads(resp.text)
    if hasattr(resp, "body") and resp.body is not None:
        return json.loads(resp.body.decode("utf-8"))
    raise AssertionError(f"Cannot extract JSON from response: {resp!r}")


class StudioDbErrorClassificationTest(unittest.TestCase):
    def setUp(self):
        self.ctx = _RouteImportContext()
        self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__, None, None, None)
        self.studio_db = self.ctx.studio_db
        self.routes = self.ctx.routes
        self.agent_routes = self.ctx.agent_routes
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            self.studio_db.folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.root / name),
        ).start()

    def test_classify_sqlite_error_covers_busy_full_readonly_corrupt_io_and_generic(self):
        busy = self.studio_db.classify_sqlite_error(sqlite3.OperationalError("database is locked"))
        self.assertEqual(busy.code, "storage_busy")
        self.assertEqual(busy.status, 503)
        self.assertTrue(busy.retryable)
        self.assertEqual(busy.retry_after, 1)
        self.assertIn("busy", busy.message.lower())

        full = self.studio_db.classify_sqlite_error(sqlite3.OperationalError("database or disk is full"))
        self.assertEqual(full.code, "storage_full")
        self.assertEqual(full.status, 500)
        self.assertFalse(full.retryable)
        self.assertIn("disk", full.message.lower())

        readonly = self.studio_db.classify_sqlite_error(
            sqlite3.OperationalError("attempt to write a readonly database")
        )
        self.assertEqual(readonly.code, "storage_readonly")
        self.assertEqual(readonly.status, 500)
        self.assertFalse(readonly.retryable)
        self.assertIn("permission", readonly.message.lower())

        corrupt = self.studio_db.classify_sqlite_error(
            sqlite3.DatabaseError("database disk image is malformed")
        )
        self.assertEqual(corrupt.code, "storage_corrupt")
        self.assertEqual(corrupt.status, 500)
        self.assertFalse(corrupt.retryable)
        self.assertNotIn("malformed", corrupt.message.lower())

        io_err = self.studio_db.classify_sqlite_error(sqlite3.OperationalError("disk I/O error"))
        self.assertEqual(io_err.code, "storage_io_error")
        self.assertEqual(io_err.status, 500)
        self.assertFalse(io_err.retryable)

        generic = self.studio_db.classify_sqlite_error(
            sqlite3.DatabaseError("internal failure at /secret/user/dir/studio.sqlite3")
        )
        self.assertEqual(generic.code, "storage_error")
        self.assertEqual(generic.status, 500)
        self.assertFalse(generic.retryable)
        self.assertNotIn("/secret/user/dir", generic.message)
        self.assertNotIn("internal failure", generic.message)

    def test_connect_and_transaction_translate_sqlite_errors_and_preserve_duplicate_preset(self):
        db_file = str(self.root / "h3c_projects" / "studio.sqlite3")
        self.studio_db.setting_set("k", {"ok": True}, path=db_file)

        # Simulated lock inside connect() becomes StudioStorageError(storage_busy)
        with mock.patch.object(
            self.studio_db,
            "_open_raw",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertRaises(self.studio_db.StudioStorageError) as ctx:
                with self.studio_db.connect(db_file):
                    pass
            self.assertEqual(ctx.exception.code, "storage_busy")
            self.assertEqual(ctx.exception.status, 503)
            self.assertTrue(ctx.exception.retryable)

        # Simulated disk-full inside transaction() becomes StudioStorageError(storage_full)
        with mock.patch.object(
            self.studio_db,
            "_open_raw",
            side_effect=sqlite3.OperationalError("database or disk is full"),
        ):
            with self.assertRaises(self.studio_db.StudioStorageError) as ctx:
                with self.studio_db.transaction(db_file):
                    pass
            self.assertEqual(ctx.exception.code, "storage_full")
            self.assertEqual(ctx.exception.status, 500)
            self.assertFalse(ctx.exception.retryable)

        # Duplicate prompt preset ID still raises FileExistsError (not swallowed as storage_error)
        self.studio_db.prompt_preset_insert(
            "preset_dup_test",
            title="Test Look",
            category="look",
            description="",
            fields={"style": "35mm"},
            path=db_file,
        )
        with self.assertRaises(FileExistsError):
            self.studio_db.prompt_preset_insert(
                "preset_dup_test",
                title="Test Look 2",
                category="look",
                description="",
                fields={"style": "35mm"},
                path=db_file,
            )

    def _sqlite_route_cases(self):
        """All 22 SQLite-backed route handlers specified in the contract."""
        return [
            # 10 project & checkpoint routes
            ("projects_list", self.routes.project_store, "list_projects", _FakeRequest()),
            (
                "project_by_sequence",
                self.routes.project_store,
                "find_project_by_sequence",
                _FakeRequest(match_info={"sequence": "seq_a"}),
            ),
            (
                "project_load",
                self.routes.project_store,
                "load_current",
                _FakeRequest(match_info={"id": "p1"}),
            ),
            (
                "project_save",
                self.routes.project_store,
                "save_current",
                _FakeRequest(match_info={"id": "p1"}, body={"sequence": "seq_a", "timeline": {}}),
            ),
            (
                "project_snapshot",
                self.routes.project_store,
                "save_workflow_snapshot",
                _FakeRequest(match_info={"id": "p1"}, body={"workflow_ui": {}, "workflow_api": {}}),
            ),
            (
                "project_checkpoint_save",
                self.routes.project_store,
                "save_checkpoint",
                _FakeRequest(
                    match_info={"id": "p1"},
                    body={"name": "v1", "timeline": {}, "sequence": "seq_a"},
                ),
            ),
            (
                "project_checkpoint_restore",
                self.routes.project_store,
                "restore_checkpoint",
                _FakeRequest(match_info={"id": "p1", "cid": "c1"}, body={}),
            ),
            (
                "project_checkpoint_delete",
                self.routes.project_store,
                "delete_checkpoint",
                _FakeRequest(match_info={"id": "p1", "cid": "c1"}),
            ),
            (
                "project_duplicate",
                self.routes.project_store,
                "duplicate_project",
                _FakeRequest(match_info={"id": "p1"}, body={"title": "Copy"}),
            ),
            (
                "project_delete",
                self.routes.project_store,
                "delete_project",
                _FakeRequest(match_info={"id": "p1"}, body={}),
            ),
            # 8 library routes
            (
                "library_projects_list",
                self.routes.library_service,
                "list_projects",
                _FakeRequest(query={"view": "active"}),
            ),
            (
                "library_project_meta",
                self.routes.library_service,
                "update_meta",
                _FakeRequest(match_info={"id": "p1"}, body={"title": "Renamed"}),
            ),
            (
                "library_project_trash",
                self.routes.library_service,
                "trash_project",
                _FakeRequest(match_info={"id": "p1"}),
            ),
            (
                "library_project_restore",
                self.routes.library_service,
                "restore_project",
                _FakeRequest(match_info={"id": "p1"}),
            ),
            (
                "library_project_delete",
                self.routes.library_service,
                "delete_project",
                _FakeRequest(match_info={"id": "p1"}, body={}),
            ),
            (
                "library_project_duplicate",
                self.routes.library_service,
                "duplicate_project",
                _FakeRequest(match_info={"id": "p1"}),
            ),
            (
                "library_bulk_action",
                self.routes.library_service,
                "bulk_action",
                _FakeRequest(body={"ids": ["p1"], "action": "trash"}),
            ),
            (
                "library_folders_manage",
                self.routes.library_service,
                "manage_folder",
                _FakeRequest(body={"action": "create", "name": "Dailies"}),
            ),
            # 4 prompt preset routes
            (
                "prompt_presets_list",
                self.routes.prompt_presets,
                "list_presets",
                _FakeRequest(query={}),
            ),
            (
                "prompt_presets_create",
                self.routes.prompt_presets,
                "create_preset",
                _FakeRequest(body={"title": "Look", "fields": {"style": "35mm"}}),
            ),
            (
                "prompt_presets_update",
                self.routes.prompt_presets,
                "update_preset",
                _FakeRequest(match_info={"id": "pr1"}, body={"title": "Look 2"}),
            ),
            (
                "prompt_presets_delete",
                self.routes.prompt_presets,
                "delete_preset",
                _FakeRequest(match_info={"id": "pr1"}),
            ),
        ]

    def test_all_22_sqlite_routes_return_503_storage_busy_on_database_locked(self):
        cases = self._sqlite_route_cases()
        self.assertEqual(len(cases), 22)

        async def _run_all():
            for handler_name, target_mod, attr_name, request in cases:
                handler = getattr(self.routes, handler_name)
                with self.assertLogs("h3_continuity.routes", level="WARNING") as log_ctx:
                    with mock.patch.object(
                        target_mod,
                        attr_name,
                        side_effect=sqlite3.OperationalError("database is locked"),
                        create=True,
                    ):
                        resp = await handler(request)
                self.assertTrue(
                    any("database is locked" in line for line in log_ctx.output),
                    f"{handler_name} should log raw sqlite lock detail server-side",
                )
                data = _response_json(resp)
                self.assertEqual(resp.status, 503, f"{handler_name} should return 503 on lock")
                self.assertEqual(data.get("ok"), False, f"{handler_name} missing ok: false")
                self.assertEqual(data.get("error_code"), "storage_busy", f"{handler_name} wrong error_code")
                self.assertIs(data.get("retryable"), True, f"{handler_name} should be retryable")
                self.assertTrue(data.get("error"), f"{handler_name} missing error message")
                self.assertIn("Retry-After", resp.headers, f"{handler_name} missing Retry-After header")
                self.assertNotIn("OperationalError", data["error"])
                self.assertNotIn("Traceback", data["error"])

        asyncio.run(_run_all())

    def test_all_22_sqlite_routes_return_500_non_retryable_on_permanent_faults(self):
        cases = self._sqlite_route_cases()
        faults = [
            (sqlite3.OperationalError("database or disk is full"), "storage_full"),
            (sqlite3.OperationalError("attempt to write a readonly database"), "storage_readonly"),
            (sqlite3.DatabaseError("database disk image is malformed (/secret/studio.sqlite3)"), "storage_corrupt"),
        ]

        async def _run_all():
            for exc, expected_code in faults:
                for handler_name, target_mod, attr_name, request in cases:
                    handler = getattr(self.routes, handler_name)
                    with self.assertLogs("h3_continuity.routes", level="ERROR") as log_ctx:
                        with mock.patch.object(
                            target_mod,
                            attr_name,
                            side_effect=exc,
                            create=True,
                        ):
                            resp = await handler(request)
                    self.assertTrue(
                        any(expected_code in line for line in log_ctx.output),
                        f"{handler_name} should log raw sqlite fault server-side",
                    )
                    data = _response_json(resp)
                    self.assertEqual(resp.status, 500, f"{handler_name} should return 500 on {expected_code}")
                    self.assertEqual(data.get("ok"), False, f"{handler_name} missing ok: false")
                    self.assertEqual(data.get("error_code"), expected_code, f"{handler_name} wrong error_code")
                    self.assertIs(data.get("retryable"), False, f"{handler_name} should not be retryable")
                    self.assertTrue(data.get("error"), f"{handler_name} missing error message")
                    self.assertNotIn("Retry-After", resp.headers)
                    self.assertNotIn("/secret/studio.sqlite3", data["error"])
                    self.assertNotIn("Traceback", data["error"])
                    self.assertNotIn("DatabaseError", data["error"])
                    self.assertNotIn("OperationalError", data["error"])

        asyncio.run(_run_all())

    def test_structured_sqlite_codes_take_precedence_over_substrings_and_bool_guard(self):
        # StudioStorageError must not inherit from RuntimeError
        self.assertFalse(issubclass(self.studio_db.StudioStorageError, RuntimeError))

        class _FakeExtendedError(sqlite3.OperationalError):
            def __init__(self, msg, *, code=None, name=None):
                super().__init__(msg)
                self.sqlite_errorcode = code
                self.sqlite_errorname = name

        # SQLITE_READONLY_DBMOVED (1032, primary 8) whose path/message mentions "locked"
        # must NOT be misclassified as retryable 503 storage_busy.
        ro = self.studio_db.classify_sqlite_error(
            _FakeExtendedError(
                "attempt to write /tmp/locked/busy/studio.sqlite3",
                code=1032,
                name="SQLITE_READONLY_DBMOVED",
            )
        )
        self.assertEqual(ro.code, "storage_readonly")
        self.assertEqual(ro.status, 500)
        self.assertFalse(ro.retryable)

        # SQLITE_CONSTRAINT_UNIQUE (2067, primary 19) whose column/message mentions "locked"
        # must fall through to non-retryable storage_error, never 503 storage_busy.
        constraint = self.studio_db.classify_sqlite_error(
            _FakeExtendedError(
                "UNIQUE constraint failed: locked_busy_column",
                code=2067,
                name="SQLITE_CONSTRAINT_UNIQUE",
            )
        )
        self.assertEqual(constraint.code, "storage_error")
        self.assertEqual(constraint.status, 500)
        self.assertFalse(constraint.retryable)

        # Boolean sqlite_errorcode must be ignored safely by the int guard.
        bool_err = self.studio_db.classify_sqlite_error(
            _FakeExtendedError("database is locked", code=True, name="")
        )
        self.assertEqual(bool_err.code, "storage_busy")
        self.assertEqual(bool_err.status, 503)

    def test_real_sqlite_lock_contention_corrupt_file_and_mid_transaction_error(self):
        db_file = str(self.root / "h3c_projects" / "real_lock.sqlite3")
        self.studio_db.setting_set("seed", {"v": 1}, path=db_file)

        # 1. Real SQLite lock contention via an exclusive transaction on a separate connection
        locker = sqlite3.connect(db_file, isolation_level=None, timeout=0.05)
        try:
            locker.execute("BEGIN EXCLUSIVE")
            orig_open_raw = self.studio_db._open_raw

            def _fast_open(path, *, wal=False):
                conn = orig_open_raw(path, wal=wal)
                conn.execute("PRAGMA busy_timeout=50")
                return conn

            with mock.patch.object(self.studio_db, "_open_raw", side_effect=_fast_open):
                with self.assertRaises(self.studio_db.StudioStorageError) as ctx:
                    self.studio_db.setting_set("blocked", {"v": 2}, path=db_file)
            self.assertEqual(ctx.exception.code, "storage_busy")
            self.assertEqual(ctx.exception.status, 503)
            self.assertTrue(ctx.exception.retryable)
        finally:
            try:
                locker.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            locker.close()

        # 2. Real non-DB / corrupt file triggers storage_corrupt
        corrupt_file = self.root / "h3c_projects" / "corrupt.sqlite3"
        corrupt_file.parent.mkdir(parents=True, exist_ok=True)
        corrupt_file.write_bytes(b"not a sqlite database header at all!\x00\xff" * 16)
        with self.assertRaises(self.studio_db.StudioStorageError) as ctx:
            self.studio_db.setting_get("seed", path=str(corrupt_file))
        self.assertEqual(ctx.exception.code, "storage_corrupt")
        self.assertEqual(ctx.exception.status, 500)
        self.assertFalse(ctx.exception.retryable)

        # 3. Mid-transaction sqlite3.Error rolls back and translates into StudioStorageError
        with self.assertRaises(self.studio_db.StudioStorageError) as ctx:
            with self.studio_db.transaction(db_file) as db:
                db.execute(
                    "INSERT OR REPLACE INTO studio_settings (key, value_json, updated) VALUES (?, ?, ?)",
                    ("uncommitted", '{"ok":true}', 1.0),
                )
                raise sqlite3.OperationalError("database or disk is full")
        self.assertEqual(ctx.exception.code, "storage_full")
        self.assertIsNone(self.studio_db.setting_get("uncommitted", path=db_file))

    def test_fts_search_re_raises_storage_faults_but_swallows_syntax_errors(self):
        def _fake_conn(exc):
            conn = mock.MagicMock()
            conn.in_transaction = False

            def _exec(sql, *args, **kwargs):
                if "MATCH" in str(sql):
                    raise exc
                return mock.MagicMock()

            conn.execute.side_effect = _exec
            return conn

        # Lock error during fts_search must propagate as StudioStorageError(storage_busy), not []
        with mock.patch.object(
            self.studio_db, "_open_raw", return_value=_fake_conn(sqlite3.OperationalError("database is locked"))
        ), mock.patch.object(self.studio_db, "_ensure_initialized"):
            with self.assertRaises(self.studio_db.StudioStorageError) as ctx:
                self.studio_db.fts_search("cinematic")
        self.assertEqual(ctx.exception.code, "storage_busy")

        # FTS5 query syntax error returns [] gracefully
        with mock.patch.object(
            self.studio_db,
            "_open_raw",
            return_value=_fake_conn(sqlite3.OperationalError('fts5: syntax error near "AND"')),
        ), mock.patch.object(self.studio_db, "_ensure_initialized"):
            self.assertEqual(self.studio_db.fts_search("cinematic"), [])

    def test_adjacent_agent_and_remaining_studio_db_routes_and_preset_409(self):
        async def _run_all():
            # 1. All 5 adjacent project/dataset routes
            adjacent_cases = [
                ("project_export", self.routes.project_store, "export_json", _FakeRequest(match_info={"id": "p1"})),
                (
                    "project_export_dataset",
                    self.routes.dataset_export,
                    "export_project_dataset",
                    _FakeRequest(match_info={"id": "p1"}, body={}),
                ),
                (
                    "datasets_export",
                    self.routes.dataset_export,
                    "export_corpus_dataset",
                    _FakeRequest(body={"project_ids": ["p1"]}),
                ),
                ("project_import", self.routes.project_store, "import_json", _FakeRequest(body={"title": "T"})),
                ("projects_migrate_legacy", self.routes.project_store, "import_legacy_h3c_state", _FakeRequest()),
            ]
            for handler_name, target_mod, attr_name, request in adjacent_cases:
                handler = getattr(self.routes, handler_name)
                with mock.patch.object(
                    target_mod,
                    attr_name,
                    side_effect=self.studio_db.StudioStorageError(
                        "storage_busy",
                        "Studio storage is temporarily busy. Please try again in a moment.",
                        status=503,
                        retryable=True,
                        retry_after=1,
                    ),
                    create=True,
                ):
                    resp = await handler(request)
                data = _response_json(resp)
                self.assertEqual(resp.status, 503, f"{handler_name} should return 503")
                self.assertEqual(data.get("error_code"), "storage_busy")
                self.assertIn("Retry-After", resp.headers)

            # 2. All 5 /h3c/agent/projects* routes
            registered = {}

            class _FakeRoutes:
                def get(self, path):
                    def _dec(fn):
                        registered[("GET", path)] = fn
                        return fn
                    return _dec

                def post(self, path):
                    def _dec(fn):
                        registered[("POST", path)] = fn
                        return fn
                    return _dec

            fake_instance = types.SimpleNamespace(routes=_FakeRoutes())
            fake_agent_projects = types.ModuleType("h3_continuity.agent_api.projects")
            for fn_name in ("list_projects", "read", "save", "register", "context"):
                setattr(fake_agent_projects, fn_name, mock.MagicMock())
            agent_pkg = sys.modules.get("h3_continuity.agent_api")
            with (
                mock.patch.dict(sys.modules, {"h3_continuity.agent_api.projects": fake_agent_projects}),
                mock.patch.object(agent_pkg, "projects", fake_agent_projects, create=True)
                if agent_pkg is not None
                else contextlib.nullcontext(),
            ):
                self.agent_routes.register(fake_instance)

            agent_cases = [
                (("GET", "/h3c/agent/projects"), "list_projects", _FakeRequest(query={})),
                (("POST", "/h3c/agent/projects/read"), "read", _FakeRequest(body={"graph": "g1"})),
                (("POST", "/h3c/agent/projects/save"), "save", _FakeRequest(body={"graph": "g1"})),
                (("POST", "/h3c/agent/projects/register"), "register", _FakeRequest(body={"graph": "g1"})),
                (("POST", "/h3c/agent/projects/context"), "context", _FakeRequest(body={"graph": "g1"})),
            ]
            for route_key, attr_name, request in agent_cases:
                handler = registered[route_key]
                with mock.patch.object(
                    fake_agent_projects,
                    attr_name,
                    side_effect=sqlite3.OperationalError("database is locked"),
                ):
                    resp = await handler(request)
                data = _response_json(resp)
                self.assertEqual(resp.status, 503, f"{route_key} should return 503")
                self.assertEqual(data.get("error_code"), "storage_busy")
                self.assertIs(data.get("retryable"), True)
                self.assertIn("Retry-After", resp.headers)

            # 3. Remaining studio_db-backed routes in routes.py including story_outline (must NOT downgrade to 400)
            busy_err = self.studio_db.StudioStorageError(
                "storage_busy",
                "Studio storage is temporarily busy. Please try again in a moment.",
                status=503,
                retryable=True,
                retry_after=1,
            )
            fake_runner = mock.AsyncMock()
            fake_runner.list_batches.side_effect = busy_err
            fake_runner.create_batch.side_effect = busy_err
            fake_runner.get_batch.side_effect = busy_err
            fake_runner.pause_batch.side_effect = busy_err
            fake_runner.resume_batch.side_effect = busy_err
            fake_runner.cancel_batch.side_effect = busy_err
            with mock.patch.object(self.routes, "_batch_runner", return_value=fake_runner):
                for handler_name, req in (
                    ("timeline_batches_list", _FakeRequest()),
                    ("timeline_batches_create", _FakeRequest(body={"sequence": "s1"})),
                    ("timeline_batch_get", _FakeRequest(match_info={"id": "b1"})),
                    ("timeline_batch_pause", _FakeRequest(match_info={"id": "b1"})),
                    ("timeline_batch_resume", _FakeRequest(match_info={"id": "b1"})),
                    ("timeline_batch_cancel", _FakeRequest(match_info={"id": "b1"})),
                ):
                    resp = await getattr(self.routes, handler_name)(req)
                    self.assertEqual(resp.status, 503, f"{handler_name} should return 503")
                    self.assertEqual(_response_json(resp).get("error_code"), "storage_busy")

            with mock.patch.object(self.routes.story_backend, "load_ai_settings", side_effect=busy_err, create=True):
                resp = await self.routes.story_settings_view(_FakeRequest())
                self.assertEqual(resp.status, 503)
                self.assertEqual(_response_json(resp).get("error_code"), "storage_busy")

            with mock.patch.object(self.routes.story_backend, "save_ai_settings", side_effect=busy_err, create=True):
                resp = await self.routes.story_settings_save(_FakeRequest(body={"model": "m1"}))
                self.assertEqual(resp.status, 503)
                self.assertEqual(_response_json(resp).get("error_code"), "storage_busy")

            with mock.patch.object(self.routes.takes, "delete", side_effect=busy_err, create=True):
                resp = await self.routes.timeline_delete_takes(_FakeRequest(body={"sequence": "s1"}))
                self.assertEqual(resp.status, 503)
                self.assertEqual(_response_json(resp).get("error_code"), "storage_busy")

            # story_outline sync path must return 503 storage_busy, NOT HTTP 400
            with mock.patch.object(
                self.routes.story_writer,
                "_resolve_timeline_from_body",
                return_value=({}, "seq_a"),
                create=True,
            ), mock.patch.object(
                self.routes.story_writer,
                "_rendered_box_ids_from_sequence",
                return_value=set(),
                create=True,
            ), mock.patch.object(
                self.routes.story_writer,
                "_resolve_snapshot_from_body",
                return_value=None,
                create=True,
            ), mock.patch.object(
                self.routes.story_writer,
                "WRITER_JOBS",
                types.SimpleNamespace(comfy=None),
                create=True,
            ), mock.patch.object(
                self.routes.story_writer,
                "outline",
                new=mock.AsyncMock(side_effect=busy_err),
                create=True,
            ):
                resp = await self.routes.story_outline(_FakeRequest(body={"sync": True}))
                self.assertEqual(resp.status, 503)
                self.assertEqual(_response_json(resp).get("error_code"), "storage_busy")
                self.assertIn("Retry-After", resp.headers)

            # 4. Route-level HTTP 409 on duplicate prompt preset ID
            with mock.patch.object(
                self.routes.prompt_presets,
                "create_preset",
                side_effect=FileExistsError("Preset 'dup' already exists."),
                create=True,
            ):
                resp = await self.routes.prompt_presets_create(
                    _FakeRequest(body={"id": "dup", "title": "Dup", "fields": {"style": "35mm"}})
                )
            self.assertEqual(resp.status, 409)
            self.assertFalse(_response_json(resp).get("ok"))

        asyncio.run(_run_all())


if __name__ == "__main__":
    unittest.main()
