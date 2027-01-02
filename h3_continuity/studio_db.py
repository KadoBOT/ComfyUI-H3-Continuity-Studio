"""Shared local SQLite persistence engine (studio.sqlite3) for H3 Continuity Studio.

Stdlib sqlite3 only (WAL mode, FTS5 search, PRAGMA user_version=1). Resolves the DB path
dynamically from folder_paths.get_system_user_directory("h3c_projects") on every call and uses
short-lived connections closed immediately after each operation for Windows temp-dir safety.
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import base64
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any

import folder_paths

DB_FILENAME = "studio.sqlite3"
SCHEMA_VERSION = 1
VALID_KV_KINDS = ("workflow", "job", "library", "deleted", "names")
MAX_FOLDER_NAME = 80
DEFAULT_FOLDER = "General"
MASTER_BIN_NAME = "Master"
MAX_BIN_NAME = 80
VALID_MEDIA_POOL_KINDS = ("video", "audio", "still", "cast")
_HEX64_RE = re.compile(r"^[a-f0-9]{64}$")
_FTS_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_UNSET = object()

_LOCKS_GUARD = threading.Lock()
_DB_LOCKS: dict[str, threading.RLock] = {}
_SCHEMA_READY: set[str] = set()
_MIGRATED_PATHS: set[str] = set()
_WAL_PATHS: set[str] = set()


class StudioStorageError(Exception):
    """Typed storage error classified from sqlite3.Error at the studio_db boundary."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 500,
        retryable: bool = False,
        retry_after: int | None = None,
        detail: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after
        self.detail = detail

    def to_payload(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": self.message,
            "error_code": self.code,
            "retryable": self.retryable,
        }


def classify_sqlite_error(exc: BaseException) -> StudioStorageError:
    """Classify a sqlite3.Error into a typed StudioStorageError with safe user copy."""
    if isinstance(exc, StudioStorageError):
        return exc
    detail = f"{type(exc).__name__}: {exc}"
    text = str(exc).lower()
    err_name = str(getattr(exc, "sqlite_errorname", "") or "").upper()
    err_code = getattr(exc, "sqlite_errorcode", None)
    primary_code = (
        (err_code & 0xFF)
        if isinstance(err_code, int) and not isinstance(err_code, bool)
        else None
    )

    def _busy() -> StudioStorageError:
        return StudioStorageError(
            "storage_busy",
            "Studio storage is temporarily busy. Please try again in a moment.",
            status=503,
            retryable=True,
            retry_after=1,
            detail=detail,
        )

    def _full() -> StudioStorageError:
        return StudioStorageError(
            "storage_full",
            "Studio storage could not be saved because the disk is full. Free up disk space and try again.",
            status=500,
            retryable=False,
            detail=detail,
        )

    def _readonly() -> StudioStorageError:
        return StudioStorageError(
            "storage_readonly",
            "Studio storage is read-only or inaccessible. Check folder permissions for your ComfyUI user directory and try again.",
            status=500,
            retryable=False,
            detail=detail,
        )

    def _corrupt() -> StudioStorageError:
        return StudioStorageError(
            "storage_corrupt",
            "Studio storage database appears damaged or unreadable. Check your ComfyUI user directory or restart ComfyUI.",
            status=500,
            retryable=False,
            detail=detail,
        )

    def _io_error() -> StudioStorageError:
        return StudioStorageError(
            "storage_io_error",
            "Studio storage encountered a disk I/O error. Check available disk space and folder permissions, then try again.",
            status=500,
            retryable=False,
            detail=detail,
        )

    # 1. Evaluate structured SQLite error names / primary codes across all categories first
    # so a real SQLITE_READONLY/CORRUPT/IOERR/CONSTRAINT whose message or path mentions
    # "locked" or "busy" is never misclassified as retryable 503 storage_busy.
    if (
        err_name.startswith("SQLITE_BUSY")
        or err_name.startswith("SQLITE_LOCKED")
        or primary_code in (5, 6)
    ):
        return _busy()

    if err_name.startswith("SQLITE_FULL") or primary_code == 13:
        return _full()

    if (
        err_name.startswith("SQLITE_READONLY")
        or err_name.startswith("SQLITE_PERM")
        or err_name.startswith("SQLITE_CANTOPEN")
        or primary_code in (3, 8, 14)
    ):
        return _readonly()

    if (
        err_name.startswith("SQLITE_CORRUPT")
        or err_name.startswith("SQLITE_NOTADB")
        or primary_code in (11, 26)
    ):
        return _corrupt()

    if err_name.startswith("SQLITE_IOERR") or primary_code == 10:
        return _io_error()

    # 2. Fall back to message substring heuristics only when structured SQLite codes
    # are absent or generic (e.g. Python <3.11 or synthetic sqlite3 errors in tests).
    if not err_name and primary_code in (None, 1):
        if "locked" in text or "busy" in text:
            return _busy()
        if (
            "disk is full" in text
            or "database or disk is full" in text
            or "no space left" in text
        ):
            return _full()
        if (
            "readonly" in text
            or "read-only" in text
            or "read only" in text
            or "permission denied" in text
            or "unable to open database file" in text
        ):
            return _readonly()
        if (
            "malformed" in text
            or "corrupt" in text
            or "not a database" in text
            or "file is encrypted" in text
        ):
            return _corrupt()
        if "disk i/o error" in text or "i/o error" in text:
            return _io_error()

    return StudioStorageError(
        "storage_error",
        "Studio storage encountered a database error. Check disk space and folder permissions, or inspect the ComfyUI server logs.",
        status=500,
        retryable=False,
        detail=detail,
    )

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS studio_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kv_state (
    key_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    graph TEXT NOT NULL,
    node TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    value_json TEXT NOT NULL,
    updated REAL NOT NULL,
    UNIQUE(kind, graph, node)
);
CREATE INDEX IF NOT EXISTS idx_kv_state_kind_updated ON kv_state(kind, updated DESC);

CREATE TABLE IF NOT EXISTS agent_projects (
    graph_hash TEXT PRIMARY KEY,
    graph TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS library_meta (
    project_key TEXT PRIMARY KEY,
    folder TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    trashed_at REAL,
    custom_title TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'studio',
    content_hash TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_library_meta_view ON library_meta(trashed_at, archived, pinned DESC, updated DESC);
CREATE INDEX IF NOT EXISTS idx_library_meta_folder ON library_meta(folder);
CREATE INDEX IF NOT EXISTS idx_library_meta_hash ON library_meta(content_hash);

CREATE TABLE IF NOT EXISTS library_folders (
    name TEXT PRIMARY KEY,
    created REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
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
CREATE INDEX IF NOT EXISTS idx_projects_sequence ON projects(sequence);
CREATE INDEX IF NOT EXISTS idx_projects_sequence_lower ON projects(LOWER(TRIM(sequence)));
CREATE INDEX IF NOT EXISTS idx_projects_updated ON projects(updated DESC);
CREATE INDEX IF NOT EXISTS idx_projects_rev_updated ON projects(revision, updated DESC, id ASC);

CREATE TABLE IF NOT EXISTS project_checkpoints (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'manual',
    sequence TEXT NOT NULL,
    box_count INTEGER NOT NULL DEFAULT 0,
    timeline_json TEXT NOT NULL,
    active_takes_json TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_project ON project_checkpoints(project_id, created DESC);

CREATE TABLE IF NOT EXISTS project_take_refs (
    sequence TEXT NOT NULL,
    owner_kind TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    take_key TEXT NOT NULL,
    entry_created TEXT NOT NULL,
    PRIMARY KEY (sequence, owner_kind, owner_id, take_key, entry_created)
);
CREATE INDEX IF NOT EXISTS idx_take_refs_sequence ON project_take_refs(sequence);
CREATE INDEX IF NOT EXISTS idx_take_refs_owner ON project_take_refs(owner_kind, owner_id);

CREATE TABLE IF NOT EXISTS studio_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS prompt_presets (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'look',
    description TEXT NOT NULL DEFAULT '',
    fields_json TEXT NOT NULL,
    style_images_json TEXT NOT NULL DEFAULT '[]',
    clip_loras_json TEXT NOT NULL DEFAULT '[]',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prompt_presets_updated ON prompt_presets(updated DESC, title ASC);

CREATE TABLE IF NOT EXISTS cast_assets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'character',
    description TEXT NOT NULL DEFAULT '',
    voice TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    pictures_json TEXT NOT NULL DEFAULT '[]',
    voice_clip_json TEXT,
    source_project_id TEXT NOT NULL DEFAULT '',
    source_entity_id TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cast_assets_updated ON cast_assets(updated DESC, name ASC);
CREATE INDEX IF NOT EXISTS idx_cast_assets_kind ON cast_assets(kind, updated DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_cast_assets_id_lower ON cast_assets(LOWER(id));

CREATE TABLE IF NOT EXISTS project_bins (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES project_bins(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    is_master INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_bins_project ON project_bins(project_id, is_master DESC, sort_order ASC, name ASC);
CREATE INDEX IF NOT EXISTS idx_project_bins_parent ON project_bins(project_id, parent_id);

CREATE TABLE IF NOT EXISTS project_media_assets (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    bin_id TEXT REFERENCES project_bins(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    filename TEXT NOT NULL DEFAULT '',
    source_key TEXT NOT NULL DEFAULT '',
    file_json TEXT NOT NULL DEFAULT '{}',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_media_assets_project ON project_media_assets(project_id, bin_id, updated DESC);
CREATE INDEX IF NOT EXISTS idx_project_media_assets_kind ON project_media_assets(project_id, kind);
CREATE INDEX IF NOT EXISTS idx_project_media_assets_source ON project_media_assets(project_id, source_key);

CREATE VIRTUAL TABLE IF NOT EXISTS projects_fts USING fts5(
    project_key UNINDEXED,
    title,
    sequence,
    folder,
    body,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS projects_fts_map (
    project_key TEXT PRIMARY KEY,
    fts_rowid INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS studio_batches (
    id TEXT PRIMARY KEY,
    sequence TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,                  -- queued | running | paused | succeeded | failed | cancelled
    mode TEXT NOT NULL,                   -- steps | unrendered
    timeline_node TEXT NOT NULL,
    context_frames INTEGER NOT NULL DEFAULT 39,
    total_steps INTEGER NOT NULL,
    current_index INTEGER NOT NULL DEFAULT 0,
    completed_steps INTEGER NOT NULL DEFAULT 0,
    current_prompt_id TEXT,
    pause_requested INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    pause_reason TEXT NOT NULL DEFAULT '',
    request_key TEXT,                     -- optional idempotency key (MCP / retries)
    request_digest TEXT,                  -- canonical SHA-256 of request payload for request_key
    error_json TEXT,                      -- {"code", "message", "node_id"?, "node_type"?, "step_index"?}
    steps_json TEXT NOT NULL,             -- JSON list of step dicts with per-step state/prompt_id/error
    graph_json TEXT NOT NULL,             -- {"prompt": {...}, "outputs": [...], "workflow": {...} | null}
    base_timeline_json TEXT NOT NULL,     -- Current timeline JSON string carried by the batch
    created REAL NOT NULL,
    updated REAL NOT NULL,
    finished REAL
);
CREATE INDEX IF NOT EXISTS idx_studio_batches_state ON studio_batches(state, created ASC);
CREATE INDEX IF NOT EXISTS idx_studio_batches_sequence ON studio_batches(sequence, updated DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_studio_batches_request_key
    ON studio_batches(request_key) WHERE request_key IS NOT NULL AND request_key != '';
CREATE INDEX IF NOT EXISTS idx_studio_batches_active_prompts
    ON studio_batches(state, current_prompt_id)
    WHERE state IN ('queued', 'running', 'paused') AND current_prompt_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS pending_media_deletes (
    staged_name TEXT PRIMARY KEY,
    sequence TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS delivery_queue_jobs (
    id TEXT PRIMARY KEY,
    sequence TEXT NOT NULL,
    state TEXT NOT NULL,                  -- queued | running | succeeded | failed | cancelled
    quality TEXT NOT NULL DEFAULT 'master',
    request_json TEXT NOT NULL,
    delivery_spec_json TEXT NOT NULL,
    output_json TEXT,
    error TEXT NOT NULL DEFAULT '',
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    started REAL,
    finished REAL
);
CREATE INDEX IF NOT EXISTS idx_delivery_queue_state ON delivery_queue_jobs(state, created ASC);
CREATE INDEX IF NOT EXISTS idx_delivery_queue_sequence ON delivery_queue_jobs(sequence, created ASC);
CREATE INDEX IF NOT EXISTS idx_delivery_queue_summary
    ON delivery_queue_jobs(
        sequence, state, created, updated, finished, id, quality,
        delivery_spec_json, output_json, error, cancel_requested, started
    );

CREATE TABLE IF NOT EXISTS generation_history (
    id TEXT PRIMARY KEY,
    sequence TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    project_title TEXT NOT NULL DEFAULT '',
    box_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'box',
    created TEXT NOT NULL,
    created_ts REAL NOT NULL DEFAULT 0.0,
    description TEXT NOT NULL DEFAULT '',
    seed TEXT NOT NULL DEFAULT '',
    thumb_path TEXT NOT NULL DEFAULT '',
    video_path TEXT NOT NULL DEFAULT '',
    take_folder TEXT NOT NULL DEFAULT '',
    models_json TEXT NOT NULL DEFAULT '[]',
    loras_json TEXT NOT NULL DEFAULT '[]',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    frames INTEGER NOT NULL DEFAULT 0,
    fps REAL NOT NULL DEFAULT 0.0,
    rating INTEGER NOT NULL DEFAULT 0,
    tag TEXT NOT NULL DEFAULT '',
    updated REAL NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_gen_history_created ON generation_history(created_ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_gen_history_sequence ON generation_history(sequence, created_ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_gen_history_project ON generation_history(project_id, created_ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_gen_history_box ON generation_history(box_id, created_ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_gen_history_rating ON generation_history(rating DESC, created_ts DESC, id DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS generation_history_fts USING fts5(
    history_id UNINDEXED,
    description,
    seed,
    sequence,
    project_title,
    box_id,
    models,
    loras,
    tag,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS generation_history_fts_map (
    history_id TEXT PRIMARY KEY,
    fts_rowid INTEGER NOT NULL
);

PRAGMA user_version = 1;
"""


def db_path() -> str:
    """Resolve studio.sqlite3 dynamically from folder_paths (or patched project_store.projects_root)."""
    import sys

    ps = sys.modules.get("h3_continuity.project_store")
    if ps is not None:
        return os.path.join(ps.projects_root(), DB_FILENAME)
    return os.path.join(folder_paths.get_system_user_directory("h3c_projects"), DB_FILENAME)


def _canonical_path(target: str) -> str:
    parent = os.path.dirname(os.path.abspath(target))
    os.makedirs(parent, exist_ok=True)
    return os.path.normcase(os.path.join(os.path.realpath(parent), os.path.basename(target)))


def _lock_for(real_path: str) -> threading.RLock:
    with _LOCKS_GUARD:
        lock = _DB_LOCKS.get(real_path)
        if lock is None:
            lock = threading.RLock()
            _DB_LOCKS[real_path] = lock
        return lock


def _open_raw(target: str, *, wal: bool | None = None) -> sqlite3.Connection:
    is_wal = (_canonical_path(target) in _WAL_PATHS) if wal is None else bool(wal)
    conn = sqlite3.connect(target, timeout=5.0, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        # Deliberate durability trade-off vs timeline_api/records.py (which keeps FULL for
        # API leases/idempotency): WAL+NORMAL is safe against process crashes and avoids
        # per-commit fsync overhead on Studio UI state/metadata; falls back to FULL off-WAL.
        conn.execute("PRAGMA synchronous=NORMAL" if is_wal else "PRAGMA synchronous=FULL")
    except BaseException:
        conn.close()
        raise
    return conn


def _count_timeline_boxes(raw_timeline_json) -> int:
    if not isinstance(raw_timeline_json, str) or not raw_timeline_json:
        return 0
    try:
        parsed = json.loads(raw_timeline_json)
    except (ValueError, TypeError):
        return 0
    if not isinstance(parsed, dict):
        return 0
    boxes = parsed.get("boxes")
    return len(boxes) if isinstance(boxes, list) else 0


def _ensure_schema(target: str, real_path: str) -> None:
    if real_path in _SCHEMA_READY and os.path.isfile(real_path):
        return
    with _lock_for(real_path):
        if real_path in _SCHEMA_READY and os.path.isfile(real_path):
            return
        os.makedirs(os.path.dirname(real_path), exist_ok=True)
        conn = _open_raw(target, wal=False)
        try:
            mode_row = conn.execute("PRAGMA journal_mode=WAL").fetchone()
            is_wal = bool(mode_row is not None and str(mode_row[0]).lower() == "wal")
            conn.execute("PRAGMA synchronous=NORMAL" if is_wal else "PRAGMA synchronous=FULL")
            conn.executescript(_SCHEMA_SQL)
            project_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()
            }
            if "checkpoint_name" not in project_cols:
                conn.execute(
                    "ALTER TABLE projects ADD COLUMN checkpoint_name TEXT NOT NULL DEFAULT ''"
                )
            preset_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(prompt_presets)").fetchall()
            }
            if "style_images_json" not in preset_cols:
                conn.execute(
                    "ALTER TABLE prompt_presets ADD COLUMN style_images_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "clip_loras_json" not in preset_cols:
                conn.execute(
                    "ALTER TABLE prompt_presets ADD COLUMN clip_loras_json TEXT NOT NULL DEFAULT '[]'"
                )
            checkpoint_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(project_checkpoints)").fetchall()
            }
            if "kind" not in checkpoint_cols:
                conn.execute(
                    "ALTER TABLE project_checkpoints ADD COLUMN kind TEXT NOT NULL DEFAULT 'manual'"
                )
            if "box_count" not in checkpoint_cols:
                conn.execute(
                    "ALTER TABLE project_checkpoints ADD COLUMN box_count INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_checkpoints_project_kind ON project_checkpoints(project_id, kind, created DESC)"
            )
            list_idx_cols = {
                row["name"]
                for row in conn.execute("PRAGMA index_info(idx_checkpoints_project_list)").fetchall()
            }
            if list_idx_cols and "kind" not in list_idx_cols:
                conn.execute("DROP INDEX IF EXISTS idx_checkpoints_project_list")
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_checkpoints_project_list
                ON project_checkpoints(project_id, created DESC, id DESC, name, kind, sequence, box_count, active_takes_json)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_studio_batches_active_prompts
                ON studio_batches(state, current_prompt_id)
                WHERE state IN ('queued', 'running', 'paused') AND current_prompt_id IS NOT NULL
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_delivery_queue_summary
                ON delivery_queue_jobs(
                    sequence, state, created, updated, finished, id, quality,
                    delivery_spec_json, output_json, error, cancel_requested, started
                )
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
                (DEFAULT_FOLDER, time.time()),
            )
            cp_box_count_flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'project_checkpoints_box_count_v1'"
            ).fetchone()
            if cp_box_count_flag is None or cp_box_count_flag["value"] != "1":
                conn.execute("BEGIN IMMEDIATE")
                try:
                    cp_box_count_flag = conn.execute(
                        "SELECT value FROM studio_meta WHERE key = 'project_checkpoints_box_count_v1'"
                    ).fetchone()
                    if cp_box_count_flag is None or cp_box_count_flag["value"] != "1":
                        cp_rows = conn.execute(
                            "SELECT id, timeline_json FROM project_checkpoints"
                        ).fetchall()
                        updates = [
                            (_count_timeline_boxes(row["timeline_json"]), row["id"])
                            for row in cp_rows
                        ]
                        if updates:
                            conn.executemany(
                                "UPDATE project_checkpoints SET box_count = ? WHERE id = ?",
                                updates,
                            )
                        conn.execute(
                            "INSERT OR REPLACE INTO studio_meta (key, value) VALUES ('project_checkpoints_box_count_v1', '1')"
                        )
                    conn.execute("COMMIT")
                except BaseException:
                    try:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
            fts_map_flag = conn.execute(
                "SELECT value FROM studio_meta WHERE key = 'projects_fts_map_v1'"
            ).fetchone()
            if fts_map_flag is None or fts_map_flag["value"] != "1":
                conn.execute("BEGIN IMMEDIATE")
                try:
                    fts_map_flag = conn.execute(
                        "SELECT value FROM studio_meta WHERE key = 'projects_fts_map_v1'"
                    ).fetchone()
                    if fts_map_flag is None or fts_map_flag["value"] != "1":
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO projects_fts_map (project_key, fts_rowid)
                            SELECT project_key, rowid FROM projects_fts
                            """
                        )
                        conn.execute(
                            "INSERT OR REPLACE INTO studio_meta (key, value) VALUES ('projects_fts_map_v1', '1')"
                        )
                    conn.execute("COMMIT")
                except BaseException:
                    try:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
            conn.execute("PRAGMA foreign_keys=ON")
        finally:
            conn.close()
        if is_wal:
            _WAL_PATHS.add(real_path)
        else:
            _WAL_PATHS.discard(real_path)
        _SCHEMA_READY.add(real_path)


def _uses_folder_paths_root(target: str) -> bool | None:
    try:
        fp_root = folder_paths.get_system_user_directory("h3c_projects")
    except Exception:
        return None
    if not fp_root or (isinstance(fp_root, str) and not fp_root.strip()):
        return None
    target_dir = os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(target))))
    fp_dir = os.path.normcase(os.path.realpath(os.path.abspath(fp_root)))
    return target_dir == fp_dir


def _meta_flags_present(target: str, keys: tuple[str, ...]) -> bool:
    if not keys:
        return True
    conn = _open_raw(target)
    try:
        placeholders = ",".join("?" for _ in keys)
        rows = conn.execute(
            f"SELECT key, value FROM studio_meta WHERE key IN ({placeholders})",
            keys,
        ).fetchall()
    finally:
        conn.close()
    values = {row["key"]: row["value"] for row in rows}
    return all(values.get(key) == "1" for key in keys)


def _ensure_initialized(target: str, real_path: str) -> None:
    _ensure_schema(target, real_path)
    if real_path in _MIGRATED_PATHS and os.path.isfile(real_path):
        return
    with _lock_for(real_path):
        _ensure_schema(target, real_path)
        if real_path in _MIGRATED_PATHS and os.path.isfile(real_path):
            return
        uses_fp_root = _uses_folder_paths_root(target)
        if uses_fp_root is True:
            migrate_h3c_state_if_needed(target)
            migrate_h3c_agent_if_needed(target)
            if _meta_flags_present(target, ("h3c_state_migrated_v1", "h3c_agent_migrated_v1")):
                from . import project_store

                project_store.migrate_h3c_projects_if_needed(target)
            migrate_mandatory_folders_if_needed(target)
            if _meta_flags_present(
                target,
                ("h3c_state_migrated_v1", "h3c_agent_migrated_v1", "h3c_projects_migrated_v1"),
            ):
                _MIGRATED_PATHS.add(real_path)
        elif uses_fp_root is False:
            from . import project_store

            project_store.migrate_h3c_projects_if_needed(target)
            migrate_mandatory_folders_if_needed(target)
            if _meta_flags_present(target, ("h3c_projects_migrated_v1",)):
                _MIGRATED_PATHS.add(real_path)
        else:
            migrate_mandatory_folders_if_needed(target)


@contextmanager
def connect(path: str | None = None):
    """Short-lived read-only SQLite connection (PRAGMA query_only=ON, BEGIN DEFERRED), closed immediately on exit."""
    target = path or db_path()
    real_path = _canonical_path(target)
    try:
        _ensure_initialized(target, real_path)
    except sqlite3.Error as exc:
        raise classify_sqlite_error(exc) from exc
    is_wal = real_path in _WAL_PATHS
    lock_ctx = nullcontext() if is_wal else _lock_for(real_path)
    with lock_ctx:
        conn = None
        try:
            conn = _open_raw(target, wal=is_wal)
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN DEFERRED")
            yield conn
        except sqlite3.Error as exc:
            raise classify_sqlite_error(exc) from exc
        finally:
            if conn is not None:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                conn.close()


@contextmanager
def transaction(path: str | None = None):
    """Short-lived BEGIN IMMEDIATE write transaction, committed or rolled back and closed on exit."""
    target = path or db_path()
    real_path = _canonical_path(target)
    try:
        _ensure_initialized(target, real_path)
    except sqlite3.Error as exc:
        raise classify_sqlite_error(exc) from exc
    with _lock_for(real_path):
        conn = None
        try:
            conn = _open_raw(target, wal=real_path in _WAL_PATHS)
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if conn is not None:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise classify_sqlite_error(exc) from exc
        except BaseException:
            if conn is not None:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            if conn is not None:
                conn.close()


@contextmanager
def _schema_transaction(target: str, real_path: str):
    """Transaction that initializes schema only (used by migration entrypoints)."""
    try:
        _ensure_schema(target, real_path)
    except sqlite3.Error as exc:
        raise classify_sqlite_error(exc) from exc
    with _lock_for(real_path):
        conn = None
        try:
            conn = _open_raw(target, wal=real_path in _WAL_PATHS)
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if conn is not None:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise classify_sqlite_error(exc) from exc
        except BaseException:
            if conn is not None:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            if conn is not None:
                conn.close()


def _encode_json(value: Any, *, compact: bool = False) -> str:
    if compact:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


# ---------------------------------------------------------------------------
# Non-destructive legacy migrations
# ---------------------------------------------------------------------------

def migrate_h3c_state_if_needed(path: str | None = None) -> int:
    """Import legacy h3c_state/*.json into kv_state once per DB without modifying source files."""
    target = path or db_path()
    real_path = _canonical_path(target)
    with _lock_for(real_path):
        with _schema_transaction(target, real_path) as db:
            row = db.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_state_migrated_v1'"
            ).fetchone()
            if row is not None and row["value"] == "1":
                return 0

            imported = 0
            try:
                raw_state_root = folder_paths.get_system_user_directory("h3c_state")
            except Exception:
                return 0
            if not raw_state_root or (isinstance(raw_state_root, str) and not raw_state_root.strip()):
                return 0
            state_root = Path(raw_state_root)
            try:
                is_dir = state_root.is_dir()
            except OSError:
                return 0

            if is_dir:
                try:
                    entries = sorted(state_root.glob("*.json"))
                except OSError:
                    return 0
                names_digest = key_hash("names", "library", "names")
                for entry in entries:
                    stem = entry.stem
                    if not _HEX64_RE.fullmatch(stem):
                        continue
                    try:
                        with open(entry, encoding="utf-8") as stream:
                            record = json.load(stream)
                    except (OSError, ValueError, TypeError):
                        continue
                    if (
                        not isinstance(record, dict)
                        or type(record.get("revision")) is not int
                        or "value" not in record
                    ):
                        continue
                    val = record["value"]
                    try:
                        encoded = _encode_json(val)
                    except (ValueError, TypeError):
                        continue

                    if (
                        isinstance(val, dict)
                        and val.get("format") == "h3-library"
                        and isinstance(val.get("graph"), str)
                        and 0 < len(val["graph"]) <= 256
                        and key_hash("library", val["graph"], "library") == stem
                    ):
                        kind, graph, node = "library", val["graph"], "library"
                    elif (
                        isinstance(val, dict)
                        and val.get("format") == "h3-names"
                        and stem == names_digest
                    ):
                        kind, graph, node = "names", "library", "names"
                    else:
                        kind, graph, node = "legacy", stem, stem

                    try:
                        updated = (
                            float(val["updated"])
                            if isinstance(val, dict) and isinstance(val.get("updated"), (int, float))
                            else entry.stat().st_mtime
                        )
                    except OSError:
                        updated = time.time()

                    cur = db.execute(
                        """
                        INSERT OR IGNORE INTO kv_state
                            (key_hash, kind, graph, node, revision, value_json, updated)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (stem, kind, graph, node, record["revision"], encoded, updated),
                    )
                    if cur.rowcount > 0:
                        imported += 1

            db.execute(
                "INSERT OR REPLACE INTO studio_meta (key, value) VALUES ('h3c_state_migrated_v1', '1')"
            )
            return imported


def migrate_h3c_agent_if_needed(path: str | None = None) -> int:
    """Import legacy h3c_agent/projects/*.json into agent_projects once per DB without modifying source files."""
    target = path or db_path()
    real_path = _canonical_path(target)
    with _lock_for(real_path):
        with _schema_transaction(target, real_path) as db:
            row = db.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_agent_migrated_v1'"
            ).fetchone()
            if row is not None and row["value"] == "1":
                return 0

            imported = 0
            try:
                raw_agent_root = folder_paths.get_system_user_directory("h3c_agent")
            except Exception:
                return 0
            if not raw_agent_root or (isinstance(raw_agent_root, str) and not raw_agent_root.strip()):
                return 0
            agent_root = Path(raw_agent_root) / "projects"
            try:
                is_dir = agent_root.is_dir()
            except OSError:
                return 0

            if is_dir:
                try:
                    entries = sorted(agent_root.glob("*.json"))
                except OSError:
                    return 0
                for entry in entries:
                    stem = entry.stem
                    if not _HEX64_RE.fullmatch(stem):
                        continue
                    try:
                        with open(entry, encoding="utf-8") as stream:
                            data = json.load(stream)
                    except (OSError, ValueError, TypeError):
                        continue
                    if not isinstance(data, dict):
                        continue
                    try:
                        encoded = _encode_json(data, compact=True)
                    except (ValueError, TypeError):
                        continue

                    target_info = data.get("target")
                    graph = (
                        target_info.get("graph")
                        if isinstance(target_info, dict) and isinstance(target_info.get("graph"), str) and target_info.get("graph")
                        else stem
                    )
                    try:
                        updated = entry.stat().st_mtime
                    except OSError:
                        updated = time.time()

                    cur = db.execute(
                        """
                        INSERT OR IGNORE INTO agent_projects
                            (graph_hash, graph, value_json, updated)
                        VALUES (?, ?, ?, ?)
                        """,
                        (stem, graph, encoded, updated),
                    )
                    if cur.rowcount > 0:
                        imported += 1

            db.execute(
                "INSERT OR REPLACE INTO studio_meta (key, value) VALUES ('h3c_agent_migrated_v1', '1')"
            )
            return imported


def migrate_mandatory_folders_if_needed(path: str | None = None) -> int:
    """One-time idempotent migration enforcing mandatory General folder and projects.checkpoint_name."""
    target = path or db_path()
    real_path = _canonical_path(target)
    with _lock_for(real_path):
        with _schema_transaction(target, real_path) as db:
            row = db.execute(
                "SELECT value FROM studio_meta WHERE key = 'mandatory_folders_v1'"
            ).fetchone()
            if row is not None and row["value"] == "1":
                return 0

            now = time.time()
            db.execute(
                "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
                (DEFAULT_FOLDER, now),
            )

            # 1) Backfill projects.checkpoint_name from story_settings_json.legacy_checkpoint_name.
            cp_updated: set[str] = set()
            cp_rows = db.execute(
                """
                SELECT id, story_settings_json
                FROM projects
                WHERE revision > 0
                  AND checkpoint_name = ''
                  AND story_settings_json LIKE '%legacy_checkpoint_name%'
                """
            ).fetchall()
            for cp_row in cp_rows:
                try:
                    ss = json.loads(cp_row["story_settings_json"] or "{}")
                except ValueError:
                    continue
                if isinstance(ss, dict):
                    cp_name = str(ss.get("legacy_checkpoint_name") or "")
                    if cp_name:
                        db.execute(
                            "UPDATE projects SET checkpoint_name = ? WHERE id = ?",
                            (cp_name, cp_row["id"]),
                        )
                        cp_updated.add(cp_row["id"])

            # 2) Create missing library_meta rows (folder='General') for saved projects.
            touched_folder_keys: list[str] = []
            missing_meta_parsed: dict[str, tuple[str, str, dict[str, Any], dict[str, Any]]] = {}
            missing_rows = db.execute(
                """
                SELECT p.id, p.title, p.sequence, p.timeline_json, p.story_settings_json,
                       p.checkpoint_name, p.created, p.updated
                FROM projects p
                LEFT JOIN library_meta m ON m.project_key = p.id
                WHERE p.revision > 0 AND m.project_key IS NULL
                """
            ).fetchall()
            for mrow in missing_rows:
                pid = mrow["id"]
                title = mrow["title"] or "Untitled project"
                sequence = mrow["sequence"] or ""
                try:
                    tl = json.loads(mrow["timeline_json"] or "{}")
                    if not isinstance(tl, dict):
                        tl = {}
                except ValueError:
                    tl = {}
                try:
                    ss = json.loads(mrow["story_settings_json"] or "{}")
                    if not isinstance(ss, dict):
                        ss = {}
                except ValueError:
                    ss = {}
                boxes = tl.get("boxes") if isinstance(tl.get("boxes"), list) else []
                content_hash = compute_content_hash(title, sequence, boxes)
                cp_name = mrow["checkpoint_name"] or str(ss.get("legacy_checkpoint_name") or "")
                origin = "legacy" if cp_name else "studio"
                created_ts = float(mrow["created"] or mrow["updated"] or now)
                updated_ts = float(mrow["updated"] or created_ts)
                db.execute(
                    """
                    INSERT OR IGNORE INTO library_meta
                        (project_key, folder, pinned, archived, trashed_at, custom_title,
                         origin, content_hash, created, updated)
                    VALUES (?, ?, 0, 0, NULL, '', ?, ?, ?, ?)
                    """,
                    (pid, DEFAULT_FOLDER, origin, content_hash, created_ts, updated_ts),
                )
                touched_folder_keys.append(pid)
                missing_meta_parsed[pid] = (title, sequence, tl, ss)

            # 3) Move empty/whitespace library_meta.folder rows into General.
            empty_cond = "TRIM(folder, ' ' || char(9) || char(10) || char(13)) = ''"
            empty_rows = db.execute(
                f"SELECT project_key FROM library_meta WHERE {empty_cond}"
            ).fetchall()
            empty_keys = [r["project_key"] for r in empty_rows]
            if empty_keys:
                db.execute(
                    f"UPDATE library_meta SET folder = ?, updated = ? WHERE {empty_cond}",
                    (DEFAULT_FOLDER, now),
                )
                touched_folder_keys.extend(empty_keys)

            # 4) Refresh projects_fts ONLY for touched project IDs (zero timeline_json reads for indexed rows).
            deduped_touched = list(dict.fromkeys(touched_folder_keys))
            updated_fts = _update_fts_folder_in_tx(db, deduped_touched, DEFAULT_FOLDER)
            missing_fts = [pid for pid in deduped_touched if pid not in updated_fts]
            if missing_fts:
                from . import project_store

                chunk_size = 400
                for idx in range(0, len(missing_fts), chunk_size):
                    chunk = missing_fts[idx : idx + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = db.execute(
                        f"""
                        SELECT p.id, p.title, p.sequence, p.timeline_json, p.story_settings_json,
                               COALESCE(m.custom_title, '') AS custom_title
                        FROM projects p
                        LEFT JOIN library_meta m ON m.project_key = p.id
                        WHERE p.revision > 0 AND p.id IN ({placeholders})
                        """,
                        chunk,
                    ).fetchall()
                    for prow in rows:
                        pid = prow["id"]
                        if pid in missing_meta_parsed:
                            title, sequence, tl, ss = missing_meta_parsed[pid]
                        else:
                            title = prow["title"] or ""
                            sequence = prow["sequence"] or ""
                            try:
                                tl = json.loads(prow["timeline_json"] or "{}")
                                if not isinstance(tl, dict):
                                    tl = {}
                            except ValueError:
                                tl = {}
                            try:
                                ss = json.loads(prow["story_settings_json"] or "{}")
                                if not isinstance(ss, dict):
                                    ss = {}
                            except ValueError:
                                ss = {}
                        custom_title = prow["custom_title"] or ""
                        fts_title = (
                            f"{custom_title} {title}".strip()
                            if custom_title and custom_title != title
                            else title
                        )
                        fts_body = project_store._extract_fts_body(tl, ss)
                        fts_upsert_in_tx(
                            db,
                            pid,
                            title=fts_title or "",
                            sequence=sequence or "",
                            folder=DEFAULT_FOLDER,
                            body=fts_body or "",
                        )

            db.execute(
                "INSERT OR REPLACE INTO studio_meta (key, value) VALUES ('mandatory_folders_v1', '1')"
            )
            return len(set(deduped_touched) | cp_updated)


# ---------------------------------------------------------------------------
# KV state (backs main's saved_state / story_library / story_names)
# ---------------------------------------------------------------------------

def key_hash(kind: str, graph: str, node: str) -> str:
    if kind not in VALID_KV_KINDS or not all(
        isinstance(value, str) and 0 < len(value) <= 256 for value in (graph, node)
    ):
        raise ValueError("A saved H3 state needs a workflow and node identity.")
    return hashlib.sha256(json.dumps([kind, graph, node]).encode()).hexdigest()


def kv_deleted(graph: str) -> bool:
    if not isinstance(graph, str) or not (0 < len(graph) <= 256):
        return False
    digest = key_hash("deleted", graph, "library")
    with connect() as db:
        row = db.execute("SELECT 1 FROM kv_state WHERE key_hash = ?", (digest,)).fetchone()
        return row is not None


def kv_read(kind: str, graph: str, node: str) -> dict[str, Any]:
    digest = key_hash(kind, graph, node)
    with connect() as db:
        if kind in ("workflow", "job"):
            del_digest = key_hash("deleted", graph, "library")
            if db.execute("SELECT 1 FROM kv_state WHERE key_hash = ?", (del_digest,)).fetchone() is not None:
                return {"revision": 0, "value": None}
        row = db.execute(
            "SELECT revision, value_json FROM kv_state WHERE key_hash = ?", (digest,)
        ).fetchone()
        if row is None:
            return {"revision": 0, "value": None}
        return {"revision": int(row["revision"]), "value": json.loads(row["value_json"])}


def kv_read_by_hash(digest: str) -> dict[str, Any] | None:
    if not isinstance(digest, str) or not _HEX64_RE.fullmatch(digest):
        return None
    with connect() as db:
        row = db.execute(
            """
            SELECT key_hash, kind, graph, node, revision, value_json, updated
            FROM kv_state WHERE key_hash = ?
            """,
            (digest,),
        ).fetchone()
        if row is None:
            return None
        return {
            "key_hash": row["key_hash"],
            "kind": row["kind"],
            "graph": row["graph"],
            "node": row["node"],
            "revision": int(row["revision"]),
            "value": json.loads(row["value_json"]),
            "updated": float(row["updated"]),
        }


def kv_write(
    kind: str,
    graph: str,
    node: str,
    value: Any,
    revision: int | None = None,
    *,
    check_deleted: bool = True,
) -> dict[str, Any]:
    digest = key_hash(kind, graph, node)
    encoded = _encode_json(value)
    now = time.time()
    with transaction() as db:
        if check_deleted and kind != "deleted":
            del_digest = key_hash("deleted", graph, "library")
            if db.execute("SELECT 1 FROM kv_state WHERE key_hash = ?", (del_digest,)).fetchone() is not None:
                raise ValueError("This story was permanently deleted. Start a new project to save new work.")
        row = db.execute(
            "SELECT revision, value_json FROM kv_state WHERE key_hash = ?", (digest,)
        ).fetchone()
        current_rev = int(row["revision"]) if row is not None else 0
        current_val = json.loads(row["value_json"]) if row is not None else None
        if revision is not None and current_rev != revision:
            return {"revision": current_rev, "value": current_val, "conflict": True}
        new_rev = current_rev + 1
        db.execute(
            """
            INSERT INTO kv_state (key_hash, kind, graph, node, revision, value_json, updated)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key_hash) DO UPDATE SET
                kind = excluded.kind,
                graph = excluded.graph,
                node = excluded.node,
                revision = excluded.revision,
                value_json = excluded.value_json,
                updated = excluded.updated
            """,
            (digest, kind, graph, node, new_rev, encoded, now),
        )
        return {"revision": new_rev, "value": value}


def kv_delete(kind: str, graph: str, node: str) -> bool:
    digest = key_hash(kind, graph, node)
    with transaction() as db:
        cur = db.execute("DELETE FROM kv_state WHERE key_hash = ?", (digest,))
        return cur.rowcount > 0


def kv_list_kind(kind: str) -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute(
            """
            SELECT key_hash, kind, graph, node, revision, value_json, updated
            FROM kv_state
            WHERE kind = ?
            ORDER BY updated DESC
            """,
            (kind,),
        ).fetchall()
        return [
            {
                "key_hash": row["key_hash"],
                "kind": row["kind"],
                "graph": row["graph"],
                "node": row["node"],
                "revision": int(row["revision"]),
                "value": json.loads(row["value_json"]),
                "updated": float(row["updated"]),
            }
            for row in rows
        ]


# ---------------------------------------------------------------------------
# Agent project snapshots (backs main's agent_api/projects.py)
# ---------------------------------------------------------------------------

def agent_read(graph: str) -> dict[str, Any]:
    digest = hashlib.sha256(graph.encode()).hexdigest()
    with connect() as db:
        row = db.execute(
            "SELECT value_json FROM agent_projects WHERE graph_hash = ?", (digest,)
        ).fetchone()
        if row is None:
            return {}
        return json.loads(row["value_json"])


def agent_write(graph: str, value: dict[str, Any]) -> None:
    digest = hashlib.sha256(graph.encode()).hexdigest()
    encoded = _encode_json(value, compact=True)
    now = time.time()
    with transaction() as db:
        db.execute(
            """
            INSERT INTO agent_projects (graph_hash, graph, value_json, updated)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(graph_hash) DO UPDATE SET
                graph = excluded.graph,
                value_json = excluded.value_json,
                updated = excluded.updated
            """,
            (digest, graph, encoded, now),
        )


def agent_list() -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute("SELECT value_json FROM agent_projects").fetchall()
        return [json.loads(row["value_json"]) for row in rows]


# ---------------------------------------------------------------------------
# Library metadata & single-level folders
# ---------------------------------------------------------------------------

def _meta_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "project_key": row["project_key"],
        "folder": row["folder"],
        "pinned": bool(row["pinned"]),
        "archived": bool(row["archived"]),
        "trashed_at": float(row["trashed_at"]) if row["trashed_at"] is not None else None,
        "custom_title": row["custom_title"],
        "origin": row["origin"],
        "content_hash": row["content_hash"],
        "created": float(row["created"]),
        "updated": float(row["updated"]),
    }


def _normalize_folder_name(name: str, *, allow_empty: bool = False) -> str:
    if not isinstance(name, str):
        raise ValueError("Folder name must be text.")
    cleaned = " ".join(name.split())
    if not cleaned:
        if allow_empty:
            return ""
        raise ValueError("Give the folder a name.")
    if len(cleaned) > MAX_FOLDER_NAME:
        raise ValueError(f"A folder name can have at most {MAX_FOLDER_NAME} characters.")
    return cleaned


def _validate_mandatory_folder(name: str) -> str:
    if not isinstance(name, str):
        raise ValueError("Folder name must be text.")
    cleaned = " ".join(name.split())
    if not cleaned:
        raise ValueError("Every project must belong to a folder.")
    return _normalize_folder_name(cleaned, allow_empty=False)


def _update_fts_folder_in_tx(
    db: sqlite3.Connection, project_keys: list[str], folder: str
) -> set[str]:
    """Update only the `folder` column of existing projects_fts rows without reading timeline_json."""
    unique_keys = list(dict.fromkeys(k for k in project_keys if k))
    if not unique_keys:
        return set()
    updated_keys: set[str] = set()
    chunk_size = 400
    for idx in range(0, len(unique_keys), chunk_size):
        chunk = unique_keys[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = db.execute(
            f"""
            SELECT m.project_key, m.fts_rowid, f.title, f.sequence, f.body
            FROM projects_fts_map m
            JOIN projects_fts f ON f.rowid = m.fts_rowid
            WHERE m.project_key IN ({placeholders})
            """,
            chunk,
        ).fetchall()
        if not rows:
            continue
        for row in rows:
            key = row["project_key"]
            db.execute("DELETE FROM projects_fts WHERE rowid = ?", (int(row["fts_rowid"]),))
            cur = db.execute(
                """
                INSERT INTO projects_fts (project_key, title, sequence, folder, body)
                VALUES (?, ?, ?, ?, ?)
                """,
                (key, row["title"], row["sequence"], folder, row["body"]),
            )
            db.execute(
                """
                INSERT OR REPLACE INTO projects_fts_map (project_key, fts_rowid)
                VALUES (?, ?)
                """,
                (key, int(cur.lastrowid)),
            )
            updated_keys.add(key)
    return updated_keys


def meta_get(project_key: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute(
            "SELECT * FROM library_meta WHERE project_key = ?", (project_key,)
        ).fetchone()
        return _meta_row_to_dict(row) if row is not None else None


def meta_get_many(project_keys: list[str] | None = None) -> dict[str, dict[str, Any]]:
    with connect() as db:
        if project_keys is None:
            rows = db.execute("SELECT * FROM library_meta").fetchall()
            return {row["project_key"]: _meta_row_to_dict(row) for row in rows}
        if not project_keys:
            return {}
        result: dict[str, dict[str, Any]] = {}
        chunk_size = 400
        for idx in range(0, len(project_keys), chunk_size):
            chunk = project_keys[idx : idx + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = db.execute(
                f"SELECT * FROM library_meta WHERE project_key IN ({placeholders})", chunk
            ).fetchall()
            for row in rows:
                result[row["project_key"]] = _meta_row_to_dict(row)
        return result


def meta_upsert(
    project_key: str,
    *,
    folder: str | None = None,
    pinned: bool | None = None,
    archived: bool | None = None,
    trashed_at: Any = _UNSET,
    custom_title: str | None = None,
    origin: str | None = None,
    content_hash: str | None = None,
    created: float | None = None,
    updated: float | None = None,
) -> dict[str, Any]:
    if not isinstance(project_key, str) or not project_key:
        raise ValueError("project_key is required.")
    norm_folder = _validate_mandatory_folder(folder) if folder is not None else None
    now = time.time()
    with transaction() as db:
        existing = db.execute(
            "SELECT * FROM library_meta WHERE project_key = ?", (project_key,)
        ).fetchone()
        if existing is not None:
            existing_folder = (existing["folder"] or "").strip()
            final_folder = (
                norm_folder if norm_folder is not None else (existing_folder or DEFAULT_FOLDER)
            )
            final_pinned = int(bool(pinned)) if pinned is not None else int(existing["pinned"])
            final_archived = int(bool(archived)) if archived is not None else int(existing["archived"])
            final_trashed = (
                existing["trashed_at"]
                if trashed_at is _UNSET
                else (float(trashed_at) if trashed_at is not None else None)
            )
            final_title = custom_title if custom_title is not None else existing["custom_title"]
            final_origin = origin if origin is not None else existing["origin"]
            final_hash = content_hash if content_hash is not None else existing["content_hash"]
            final_created = float(created) if created is not None else float(existing["created"])
            final_updated = float(updated) if updated is not None else now
        else:
            final_folder = norm_folder if norm_folder is not None else DEFAULT_FOLDER
            final_pinned = int(bool(pinned)) if pinned is not None else 0
            final_archived = int(bool(archived)) if archived is not None else 0
            final_trashed = (
                None
                if trashed_at is _UNSET or trashed_at is None
                else float(trashed_at)
            )
            final_title = custom_title if custom_title is not None else ""
            final_origin = origin if origin is not None else "studio"
            final_hash = content_hash if content_hash is not None else ""
            final_created = float(created) if created is not None else now
            final_updated = float(updated) if updated is not None else now

        db.execute(
            "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
            (final_folder, now),
        )

        db.execute(
            """
            INSERT INTO library_meta
                (project_key, folder, pinned, archived, trashed_at, custom_title,
                 origin, content_hash, created, updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_key) DO UPDATE SET
                folder = excluded.folder,
                pinned = excluded.pinned,
                archived = excluded.archived,
                trashed_at = excluded.trashed_at,
                custom_title = excluded.custom_title,
                origin = excluded.origin,
                content_hash = excluded.content_hash,
                created = excluded.created,
                updated = excluded.updated
            """,
            (
                project_key,
                final_folder,
                final_pinned,
                final_archived,
                final_trashed,
                final_title,
                final_origin,
                final_hash,
                final_created,
                final_updated,
            ),
        )
        if norm_folder is not None or (existing is not None and final_folder != existing["folder"]):
            _update_fts_folder_in_tx(db, [project_key], final_folder)
        row = db.execute(
            "SELECT * FROM library_meta WHERE project_key = ?", (project_key,)
        ).fetchone()
        return _meta_row_to_dict(row)


def meta_upsert_many(
    project_keys: list[str],
    *,
    folder: str | None = None,
    pinned: bool | None = None,
    archived: bool | None = None,
    trashed_at: Any = _UNSET,
    updated: float | None = None,
    db: sqlite3.Connection | None = None,
) -> set[str]:
    """Batch-upsert library_meta and library_folders for multiple project keys in one transaction.

    Returns the set of project keys for which a new library_meta row was created.
    """
    unique_keys = list(dict.fromkeys(project_keys))
    if not unique_keys:
        return set()
    for key in unique_keys:
        if not isinstance(key, str) or not key:
            raise ValueError("project_key is required.")
    norm_folder = _validate_mandatory_folder(folder) if folder is not None else None
    now = time.time()
    final_updated = float(updated) if updated is not None else now

    def _run(conn: sqlite3.Connection) -> set[str]:
        existing_by_key: dict[str, sqlite3.Row] = {}
        chunk_size = 400
        for idx in range(0, len(unique_keys), chunk_size):
            chunk = unique_keys[idx : idx + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT * FROM library_meta WHERE project_key IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                existing_by_key[row["project_key"]] = row

        created_keys: set[str] = set()
        folders_to_ensure: set[str] = set()
        fts_keys_by_folder: dict[str, list[str]] = {}
        upsert_params: list[tuple[Any, ...]] = []

        for key in unique_keys:
            existing = existing_by_key.get(key)
            if existing is not None:
                existing_folder = (existing["folder"] or "").strip()
                final_folder = (
                    norm_folder if norm_folder is not None else (existing_folder or DEFAULT_FOLDER)
                )
                final_pinned = int(bool(pinned)) if pinned is not None else int(existing["pinned"])
                final_archived = (
                    int(bool(archived)) if archived is not None else int(existing["archived"])
                )
                final_trashed = (
                    existing["trashed_at"]
                    if trashed_at is _UNSET
                    else (float(trashed_at) if trashed_at is not None else None)
                )
                final_title = existing["custom_title"]
                final_origin = existing["origin"]
                final_hash = existing["content_hash"]
                final_created = float(existing["created"])
                if norm_folder is not None or final_folder != existing["folder"]:
                    fts_keys_by_folder.setdefault(final_folder, []).append(key)
            else:
                created_keys.add(key)
                final_folder = norm_folder if norm_folder is not None else DEFAULT_FOLDER
                final_pinned = int(bool(pinned)) if pinned is not None else 0
                final_archived = int(bool(archived)) if archived is not None else 0
                final_trashed = (
                    None
                    if trashed_at is _UNSET or trashed_at is None
                    else float(trashed_at)
                )
                final_title = ""
                final_origin = "studio"
                final_hash = ""
                final_created = now
                if norm_folder is not None:
                    fts_keys_by_folder.setdefault(final_folder, []).append(key)

            folders_to_ensure.add(final_folder)
            upsert_params.append(
                (
                    key,
                    final_folder,
                    final_pinned,
                    final_archived,
                    final_trashed,
                    final_title,
                    final_origin,
                    final_hash,
                    final_created,
                    final_updated,
                )
            )

        conn.executemany(
            "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
            [(fname, now) for fname in folders_to_ensure],
        )
        conn.executemany(
            """
            INSERT INTO library_meta
                (project_key, folder, pinned, archived, trashed_at, custom_title,
                 origin, content_hash, created, updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_key) DO UPDATE SET
                folder = excluded.folder,
                pinned = excluded.pinned,
                archived = excluded.archived,
                trashed_at = excluded.trashed_at,
                custom_title = excluded.custom_title,
                origin = excluded.origin,
                content_hash = excluded.content_hash,
                created = excluded.created,
                updated = excluded.updated
            """,
            upsert_params,
        )
        for target_folder, keys_for_folder in fts_keys_by_folder.items():
            _update_fts_folder_in_tx(conn, keys_for_folder, target_folder)
        return created_keys

    if db is not None:
        return _run(db)
    with transaction() as conn:
        return _run(conn)


def meta_delete(project_key: str) -> None:
    with transaction() as db:
        db.execute("DELETE FROM library_meta WHERE project_key = ?", (project_key,))


def folders_list() -> list[str]:
    with connect() as db:
        rows = db.execute(
            """
            SELECT name FROM library_folders
            UNION
            SELECT DISTINCT folder AS name FROM library_meta WHERE folder != ''
            """
        ).fetchall()
        names = [row["name"] for row in rows if row["name"]]
        return sorted(names, key=lambda item: (item.lower(), item))


def folder_create(name: str) -> str:
    cleaned = _normalize_folder_name(name)
    now = time.time()
    with transaction() as db:
        db.execute(
            "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
            (cleaned, now),
        )
    return cleaned


def folder_rename(old_name: str, new_name: str) -> str:
    old_clean = _normalize_folder_name(old_name)
    if old_clean == DEFAULT_FOLDER:
        raise ValueError(f"The default '{DEFAULT_FOLDER}' folder cannot be renamed.")
    new_clean = _normalize_folder_name(new_name)
    if old_clean == new_clean:
        return new_clean
    now = time.time()
    with transaction() as db:
        exists_folder = db.execute(
            "SELECT 1 FROM library_folders WHERE name = ?", (old_clean,)
        ).fetchone()
        exists_meta = db.execute(
            "SELECT 1 FROM library_meta WHERE folder = ? LIMIT 1", (old_clean,)
        ).fetchone()
        if exists_folder is None and exists_meta is None:
            raise ValueError(f"Folder '{old_clean}' does not exist.")
        affected = [
            row["project_key"]
            for row in db.execute(
                "SELECT project_key FROM library_meta WHERE folder = ?", (old_clean,)
            ).fetchall()
        ]
        db.execute(
            "UPDATE library_meta SET folder = ?, updated = ? WHERE folder = ?",
            (new_clean, now, old_clean),
        )
        db.execute("DELETE FROM library_folders WHERE name = ?", (old_clean,))
        db.execute(
            "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
            (new_clean, now),
        )
        _update_fts_folder_in_tx(db, affected, new_clean)
    return new_clean


def folder_delete(name: str, move_to: str | None = None) -> str:
    cleaned = _normalize_folder_name(name)
    if cleaned == DEFAULT_FOLDER:
        raise ValueError(f"The default '{DEFAULT_FOLDER}' folder cannot be deleted.")
    if move_to is None:
        target = DEFAULT_FOLDER
    else:
        if not isinstance(move_to, str):
            raise ValueError("Destination folder name must be text.")
        target = _normalize_folder_name(move_to) if move_to.strip() else DEFAULT_FOLDER
    if target == cleaned:
        raise ValueError("Choose a different destination folder.")
    now = time.time()
    with transaction() as db:
        db.execute(
            "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
            (target, now),
        )
        affected = [
            row["project_key"]
            for row in db.execute(
                "SELECT project_key FROM library_meta WHERE folder = ?", (cleaned,)
            ).fetchall()
        ]
        db.execute(
            "UPDATE library_meta SET folder = ?, updated = ? WHERE folder = ?",
            (target, now, cleaned),
        )
        db.execute("DELETE FROM library_folders WHERE name = ?", (cleaned,))
        _update_fts_folder_in_tx(db, affected, target)
    return target


# ---------------------------------------------------------------------------
# Full-text search (FTS5)
# ---------------------------------------------------------------------------

def sanitize_fts_query(query: str) -> str:
    """Convert arbitrary user input into a safe FTS5 MATCH expression."""
    if not isinstance(query, str):
        return ""
    tokens = _FTS_TOKEN_RE.findall(query)
    if not tokens:
        return ""
    return " ".join(f'"{tok}"*' for tok in tokens)


def fts_delete_in_tx(db: sqlite3.Connection, project_key: str) -> None:
    row = db.execute(
        "SELECT fts_rowid FROM projects_fts_map WHERE project_key = ?",
        (project_key,),
    ).fetchone()
    if row is None:
        return
    db.execute("DELETE FROM projects_fts WHERE rowid = ?", (int(row["fts_rowid"]),))
    db.execute("DELETE FROM projects_fts_map WHERE project_key = ?", (project_key,))


def fts_delete_many_in_tx(
    db: sqlite3.Connection,
    project_keys: list[str] | set[str],
    *,
    chunk_size: int = 400,
) -> None:
    keys = list(project_keys)
    if not keys:
        return
    for idx in range(0, len(keys), chunk_size):
        chunk = keys[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = db.execute(
            f"SELECT fts_rowid FROM projects_fts_map WHERE project_key IN ({placeholders})",
            chunk,
        ).fetchall()
        rowids = [int(row["fts_rowid"]) for row in rows]
        if rowids:
            rowid_placeholders = ",".join("?" for _ in rowids)
            db.execute(
                f"DELETE FROM projects_fts WHERE rowid IN ({rowid_placeholders})",
                rowids,
            )
            db.execute(
                f"DELETE FROM projects_fts_map WHERE project_key IN ({placeholders})",
                chunk,
            )


def fts_upsert_in_tx(
    db: sqlite3.Connection,
    project_key: str,
    *,
    title: str,
    sequence: str = "",
    folder: str = "",
    body: str = "",
) -> None:
    fts_delete_in_tx(db, project_key)
    cur = db.execute(
        """
        INSERT INTO projects_fts (project_key, title, sequence, folder, body)
        VALUES (?, ?, ?, ?, ?)
        """,
        (project_key, title or "", sequence or "", folder or "", body or ""),
    )
    db.execute(
        """
        INSERT OR REPLACE INTO projects_fts_map (project_key, fts_rowid)
        VALUES (?, ?)
        """,
        (project_key, int(cur.lastrowid)),
    )


def fts_upsert(
    project_key: str,
    *,
    title: str,
    sequence: str = "",
    folder: str = "",
    body: str = "",
) -> None:
    with transaction() as db:
        fts_upsert_in_tx(
            db,
            project_key,
            title=title,
            sequence=sequence,
            folder=folder,
            body=body,
        )


def fts_delete(project_key: str) -> None:
    with transaction() as db:
        fts_delete_in_tx(db, project_key)


def _is_fts_query_syntax_error(exc: sqlite3.OperationalError) -> bool:
    """Return True only for FTS5 query syntax errors, never for storage/lock/I/O/corrupt faults."""
    err_name = str(getattr(exc, "sqlite_errorname", "") or "").upper()
    err_code = getattr(exc, "sqlite_errorcode", None)
    primary_code = (
        (err_code & 0xFF)
        if isinstance(err_code, int) and not isinstance(err_code, bool)
        else None
    )
    if err_name and err_name != "SQLITE_ERROR":
        return False
    if primary_code not in (None, 1):
        return False
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "fts5: syntax error",
            "malformed match expression",
            "unterminated string",
            "no such column",
        )
    )


def fts_search(query: str) -> list[str]:
    match_expr = sanitize_fts_query(query)
    if not match_expr:
        return []
    with connect() as db:
        try:
            rows = db.execute(
                """
                SELECT project_key
                FROM projects_fts
                WHERE projects_fts MATCH ?
                ORDER BY bm25(projects_fts)
                """,
                (match_expr,),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if _is_fts_query_syntax_error(exc):
                return []
            raise
        return [row["project_key"] for row in rows]


# ---------------------------------------------------------------------------
# Global Studio settings
# ---------------------------------------------------------------------------

def setting_get(key: str, default: Any = None, *, path: str | None = None) -> Any:
    with connect(path) as db:
        row = db.execute(
            "SELECT value_json FROM studio_settings WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return default
        return json.loads(row["value_json"])


def setting_set(key: str, value: Any, *, path: str | None = None) -> None:
    encoded = _encode_json(value)
    now = time.time()
    with transaction(path) as db:
        db.execute(
            """
            INSERT INTO studio_settings (key, value_json, updated)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated = excluded.updated
            """,
            (key, encoded, now),
        )


# ---------------------------------------------------------------------------
# Workspace prompt presets
# ---------------------------------------------------------------------------

def _prompt_preset_row(row: sqlite3.Row) -> dict[str, Any]:
    style_images_raw = json.loads(row["style_images_json"] or "[]")
    clip_loras_raw = json.loads(row["clip_loras_json"] or "[]")
    return {
        "id": row["id"],
        "title": row["title"],
        "category": row["category"],
        "description": row["description"],
        "fields": json.loads(row["fields_json"] or "{}"),
        "style_images": style_images_raw if isinstance(style_images_raw, list) else [],
        "clip_loras": clip_loras_raw if isinstance(clip_loras_raw, list) else [],
        "builtin": False,
        "created": float(row["created"]),
        "updated": float(row["updated"]),
    }


def prompt_preset_list(*, path: str | None = None) -> list[dict[str, Any]]:
    with connect(path) as db:
        rows = db.execute(
            """
            SELECT id, title, category, description, fields_json, style_images_json, clip_loras_json, created, updated
            FROM prompt_presets
            ORDER BY updated DESC, LOWER(title) ASC, id ASC
            """
        ).fetchall()
        return [_prompt_preset_row(row) for row in rows]


def prompt_preset_get(preset_id: str, *, path: str | None = None) -> dict[str, Any] | None:
    with connect(path) as db:
        row = db.execute(
            """
            SELECT id, title, category, description, fields_json, style_images_json, clip_loras_json, created, updated
            FROM prompt_presets
            WHERE id = ?
            """,
            (preset_id,),
        ).fetchone()
        return _prompt_preset_row(row) if row is not None else None


def prompt_preset_insert(
    preset_id: str,
    *,
    title: str,
    category: str,
    description: str,
    fields: dict[str, Any],
    style_images: list[dict[str, Any]] | None = None,
    clip_loras: list[dict[str, Any]] | None = None,
    created: float | None = None,
    updated: float | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    ts_updated = float(now if updated is None else updated)
    ts_created = float(ts_updated if created is None else created)
    encoded = _encode_json(fields)
    encoded_images = _encode_json(list(style_images or []))
    encoded_loras = _encode_json(list(clip_loras or []))
    with transaction(path) as db:
        try:
            db.execute(
                """
                INSERT INTO prompt_presets (
                    id, title, category, description, fields_json, style_images_json, clip_loras_json, created, updated
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    preset_id,
                    title,
                    category,
                    description,
                    encoded,
                    encoded_images,
                    encoded_loras,
                    ts_created,
                    ts_updated,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise FileExistsError(f"Prompt preset already exists: {preset_id}") from exc
    return {
        "id": preset_id,
        "title": title,
        "category": category,
        "description": description,
        "fields": json.loads(encoded),
        "style_images": json.loads(encoded_images),
        "clip_loras": json.loads(encoded_loras),
        "builtin": False,
        "created": ts_created,
        "updated": ts_updated,
    }


def prompt_preset_update(
    preset_id: str,
    updater,
    *,
    updated: float | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    ts_updated = float(time.time() if updated is None else updated)
    with transaction(path) as db:
        row = db.execute(
            """
            SELECT id, title, category, description, fields_json, style_images_json, clip_loras_json, created, updated
            FROM prompt_presets
            WHERE id = ?
            """,
            (preset_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"Prompt preset not found: {preset_id}")
        existing = _prompt_preset_row(row)
        merged = updater(existing)
        title = merged["title"]
        category = merged["category"]
        description = merged["description"]
        encoded = _encode_json(merged["fields"])
        encoded_images = _encode_json(list(merged.get("style_images", existing.get("style_images", [])) or []))
        encoded_loras = _encode_json(list(merged.get("clip_loras", existing.get("clip_loras", [])) or []))
        ts_created = float(existing["created"])
        db.execute(
            """
            UPDATE prompt_presets
            SET title = ?, category = ?, description = ?, fields_json = ?,
                style_images_json = ?, clip_loras_json = ?, updated = ?
            WHERE id = ?
            """,
            (title, category, description, encoded, encoded_images, encoded_loras, ts_updated, preset_id),
        )
    return {
        "id": preset_id,
        "title": title,
        "category": category,
        "description": description,
        "fields": json.loads(encoded),
        "style_images": json.loads(encoded_images),
        "clip_loras": json.loads(encoded_loras),
        "builtin": False,
        "created": ts_created,
        "updated": ts_updated,
    }


def prompt_preset_upsert(
    preset_id: str,
    *,
    title: str,
    category: str,
    description: str,
    fields: dict[str, Any],
    style_images: list[dict[str, Any]] | None = None,
    clip_loras: list[dict[str, Any]] | None = None,
    created: float | None = None,
    updated: float | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    ts_updated = float(now if updated is None else updated)
    ts_created = float(ts_updated if created is None else created)
    encoded = _encode_json(fields)
    encoded_images = _encode_json(list(style_images or []))
    encoded_loras = _encode_json(list(clip_loras or []))
    with transaction(path) as db:
        existing = db.execute(
            "SELECT created FROM prompt_presets WHERE id = ?",
            (preset_id,),
        ).fetchone()
        if existing is not None:
            ts_created = float(existing["created"])
        db.execute(
            """
            INSERT INTO prompt_presets (
                id, title, category, description, fields_json, style_images_json, clip_loras_json, created, updated
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                category = excluded.category,
                description = excluded.description,
                fields_json = excluded.fields_json,
                style_images_json = excluded.style_images_json,
                clip_loras_json = excluded.clip_loras_json,
                updated = excluded.updated
            """,
            (
                preset_id,
                title,
                category,
                description,
                encoded,
                encoded_images,
                encoded_loras,
                ts_created,
                ts_updated,
            ),
        )
    return {
        "id": preset_id,
        "title": title,
        "category": category,
        "description": description,
        "fields": json.loads(encoded),
        "style_images": json.loads(encoded_images),
        "clip_loras": json.loads(encoded_loras),
        "builtin": False,
        "created": ts_created,
        "updated": ts_updated,
    }


def prompt_preset_delete(preset_id: str, *, path: str | None = None) -> bool:
    with transaction(path) as db:
        cursor = db.execute("DELETE FROM prompt_presets WHERE id = ?", (preset_id,))
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Workspace Cast assets (characters, places, props + shared media metadata)
# ---------------------------------------------------------------------------

def _cast_asset_row(row: sqlite3.Row) -> dict[str, Any]:
    tags_raw = json.loads(row["tags_json"] or "[]")
    pictures_raw = json.loads(row["pictures_json"] or "[]")
    voice_clip_raw = json.loads(row["voice_clip_json"]) if row["voice_clip_json"] else None
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "description": row["description"],
        "voice": row["voice"],
        "tags": tags_raw if isinstance(tags_raw, list) else [],
        "pictures": pictures_raw if isinstance(pictures_raw, list) else [],
        "voice_clip": voice_clip_raw if isinstance(voice_clip_raw, dict) else None,
        "source_project_id": row["source_project_id"] or "",
        "source_entity_id": row["source_entity_id"] or "",
        "created": float(row["created"]),
        "updated": float(row["updated"]),
    }


def cast_asset_list(*, path: str | None = None) -> list[dict[str, Any]]:
    with connect(path) as db:
        rows = db.execute(
            """
            SELECT id, name, kind, description, voice, tags_json, pictures_json,
                   voice_clip_json, source_project_id, source_entity_id, created, updated
            FROM cast_assets
            ORDER BY updated DESC, name ASC, id ASC
            """
        ).fetchall()
        return [_cast_asset_row(row) for row in rows]


def cast_asset_get(asset_id: str, *, path: str | None = None) -> dict[str, Any] | None:
    with connect(path) as db:
        row = db.execute(
            """
            SELECT id, name, kind, description, voice, tags_json, pictures_json,
                   voice_clip_json, source_project_id, source_entity_id, created, updated
            FROM cast_assets
            WHERE id = ?
            """,
            (asset_id,),
        ).fetchone()
        return _cast_asset_row(row) if row is not None else None


def cast_asset_exists_ci(asset_id: str, *, path: str | None = None) -> bool:
    with connect(path) as db:
        row = db.execute(
            "SELECT 1 FROM cast_assets WHERE LOWER(id) = LOWER(?) LIMIT 1",
            (asset_id,),
        ).fetchone()
        return row is not None


def cast_asset_insert(
    asset_id: str,
    *,
    name: str,
    kind: str,
    description: str,
    voice: str,
    tags: list[str],
    pictures: list[dict[str, Any]],
    voice_clip: dict[str, Any] | None,
    source_project_id: str = "",
    source_entity_id: str = "",
    created: float | None = None,
    updated: float | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    ts_updated = float(now if updated is None else updated)
    ts_created = float(ts_updated if created is None else created)
    tags_json = _encode_json(tags)
    pictures_json = _encode_json(pictures)
    voice_clip_json = _encode_json(voice_clip) if voice_clip is not None else None
    with transaction(path) as db:
        try:
            db.execute(
                """
                INSERT INTO cast_assets (
                    id, name, kind, description, voice, tags_json, pictures_json,
                    voice_clip_json, source_project_id, source_entity_id, created, updated
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    name,
                    kind,
                    description,
                    voice,
                    tags_json,
                    pictures_json,
                    voice_clip_json,
                    source_project_id or "",
                    source_entity_id or "",
                    ts_created,
                    ts_updated,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise FileExistsError(f"Cast asset already exists: {asset_id}") from exc
    return {
        "id": asset_id,
        "name": name,
        "kind": kind,
        "description": description,
        "voice": voice,
        "tags": json.loads(tags_json),
        "pictures": json.loads(pictures_json),
        "voice_clip": json.loads(voice_clip_json) if voice_clip_json else None,
        "source_project_id": source_project_id or "",
        "source_entity_id": source_entity_id or "",
        "created": ts_created,
        "updated": ts_updated,
    }


def cast_asset_update(
    asset_id: str,
    updater,
    *,
    updated: float | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    ts_updated = float(time.time() if updated is None else updated)
    with transaction(path) as db:
        row = db.execute(
            """
            SELECT id, name, kind, description, voice, tags_json, pictures_json,
                   voice_clip_json, source_project_id, source_entity_id, created, updated
            FROM cast_assets
            WHERE id = ?
            """,
            (asset_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"Cast asset not found: {asset_id}")
        existing = _cast_asset_row(row)
        merged = updater(existing)
        name = merged["name"]
        kind = merged["kind"]
        description = merged["description"]
        voice = merged["voice"]
        tags_json = _encode_json(merged["tags"])
        pictures_json = _encode_json(merged["pictures"])
        voice_clip_val = merged.get("voice_clip")
        voice_clip_json = _encode_json(voice_clip_val) if voice_clip_val is not None else None
        ts_created = float(existing["created"])
        db.execute(
            """
            UPDATE cast_assets
            SET name = ?, kind = ?, description = ?, voice = ?, tags_json = ?,
                pictures_json = ?, voice_clip_json = ?, updated = ?
            WHERE id = ?
            """,
            (
                name,
                kind,
                description,
                voice,
                tags_json,
                pictures_json,
                voice_clip_json,
                ts_updated,
                asset_id,
            ),
        )
    return {
        "id": asset_id,
        "name": name,
        "kind": kind,
        "description": description,
        "voice": voice,
        "tags": json.loads(tags_json),
        "pictures": json.loads(pictures_json),
        "voice_clip": json.loads(voice_clip_json) if voice_clip_json else None,
        "source_project_id": existing["source_project_id"],
        "source_entity_id": existing["source_entity_id"],
        "created": ts_created,
        "updated": ts_updated,
    }


def cast_asset_delete(asset_id: str, *, path: str | None = None) -> bool:
    with transaction(path) as db:
        cursor = db.execute("DELETE FROM cast_assets WHERE id = ?", (asset_id,))
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Project Media Pool (project_bins & project_media_assets)
# ---------------------------------------------------------------------------

def _validate_bin_name(raw_name: Any) -> str:
    if not isinstance(raw_name, str):
        raise ValueError("Bin name must be a string.")
    cleaned = " ".join(raw_name.strip().split())
    if not cleaned:
        raise ValueError("Bin name cannot be empty.")
    if len(cleaned) > MAX_BIN_NAME:
        raise ValueError(f"Bin name must be {MAX_BIN_NAME} characters or fewer.")
    return cleaned


class MediaPoolConflictError(ValueError):
    """Raised when a Media Pool asset ID collides with an entry owned by another project."""


VALID_MEDIA_FILE_TYPES = frozenset({"input", "output", "temp"})


def validate_media_pool_file_ref(file_obj: Any) -> dict[str, str]:
    """Validate and confine a Media Pool file reference dict (`filename`, `subfolder`, `type`)."""
    if file_obj is None:
        return {}
    if not isinstance(file_obj, dict):
        raise ValueError("Asset file reference must be an object.")
    if not file_obj:
        return {}
    raw_filename = file_obj.get("filename")
    raw_subfolder = file_obj.get("subfolder")
    raw_type = file_obj.get("type")
    if raw_filename is None:
        filename = ""
    elif isinstance(raw_filename, str):
        filename = raw_filename.strip()
    else:
        raise ValueError("Asset file.filename must be a string.")
    if not filename:
        if raw_subfolder not in (None, "") or raw_type not in (None, ""):
            raise ValueError("Asset file.filename is required when file metadata is provided.")
        return {}
    if (
        "\x00" in filename
        or "/" in filename
        or "\\" in filename
        or ":" in filename
        or filename in (".", "..")
        or ".." in filename
        or os.path.basename(filename) != filename
    ):
        raise ValueError("Asset file.filename contains invalid path characters.")
    out: dict[str, str] = {"filename": filename}
    if raw_subfolder is not None and raw_subfolder != "":
        if not isinstance(raw_subfolder, str):
            raise ValueError("Asset file.subfolder must be a string.")
        subfolder = raw_subfolder.strip()
        if subfolder:
            if (
                "\x00" in subfolder
                or "\\" in subfolder
                or ":" in subfolder
                or subfolder.startswith("/")
            ):
                raise ValueError("Asset file.subfolder contains invalid path characters.")
            parts = [part for part in subfolder.rstrip("/").split("/") if part != ""]
            if any(part in (".", "..") for part in parts):
                raise ValueError("Asset file.subfolder cannot contain path traversal segments.")
            normalized_sub = "/".join(parts)
            if normalized_sub:
                out["subfolder"] = normalized_sub
    if raw_type is not None and raw_type != "":
        if not isinstance(raw_type, str):
            raise ValueError("Asset file.type must be a string.")
        ftype = raw_type.strip().lower()
        if ftype:
            if ftype not in VALID_MEDIA_FILE_TYPES:
                raise ValueError("Asset file.type must be 'input', 'output', or 'temp'.")
            out["type"] = ftype
    return out


def _validate_media_kind(raw_kind: Any) -> str:
    kind = str(raw_kind or "").strip().lower()
    if kind not in VALID_MEDIA_POOL_KINDS:
        raise ValueError(f"Unsupported media kind: {raw_kind!r}")
    return kind


def _new_pool_id(prefix: str) -> str:
    return f"{prefix}_{os.urandom(8).hex()}"


def _bin_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "parent_id": row["parent_id"],
        "name": row["name"],
        "is_master": bool(row["is_master"]),
        "sort_order": int(row["sort_order"] or 0),
        "created": float(row["created"]),
        "updated": float(row["updated"]),
    }


def _media_asset_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    try:
        file_obj = json.loads(row["file_json"]) if row["file_json"] else {}
        if not isinstance(file_obj, dict):
            file_obj = {}
    except (ValueError, TypeError):
        file_obj = {}
    try:
        meta_obj = json.loads(row["meta_json"]) if row["meta_json"] else {}
        if not isinstance(meta_obj, dict):
            meta_obj = {}
    except (ValueError, TypeError):
        meta_obj = {}
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "bin_id": row["bin_id"],
        "kind": row["kind"],
        "label": row["label"],
        "filename": row["filename"] or "",
        "source_key": row["source_key"] or "",
        "file": file_obj,
        "meta": meta_obj,
        "created": float(row["created"]),
        "updated": float(row["updated"]),
    }


def _require_project_row(db: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    pid = str(project_id or "").strip()
    if not pid:
        raise ValueError("project_id is required.")
    row = db.execute("SELECT id FROM projects WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise LookupError(f"Project {pid!r} not found.")
    return row


def _ensure_master_bin_in_tx(db: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = db.execute(
        """
        SELECT id, project_id, parent_id, name, is_master, sort_order, created, updated
        FROM project_bins
        WHERE project_id = ? AND is_master = 1
        ORDER BY created ASC, id ASC
        LIMIT 1
        """,
        (project_id,),
    ).fetchone()
    if row is not None:
        return _bin_row_to_dict(row)
    now = time.time()
    bin_id = _new_pool_id("bin")
    db.execute(
        """
        INSERT INTO project_bins (id, project_id, parent_id, name, is_master, sort_order, created, updated)
        VALUES (?, ?, NULL, ?, 1, 0, ?, ?)
        """,
        (bin_id, project_id, MASTER_BIN_NAME, now, now),
    )
    return {
        "id": bin_id,
        "project_id": project_id,
        "parent_id": None,
        "name": MASTER_BIN_NAME,
        "is_master": True,
        "sort_order": 0,
        "created": now,
        "updated": now,
    }


def media_pool_has_bins(project_id: str, *, path: str | None = None) -> bool:
    with connect(path) as db:
        row = db.execute(
            "SELECT 1 FROM project_bins WHERE project_id = ? LIMIT 1",
            (project_id,),
        ).fetchone()
        return row is not None


def media_pool_ensure_master_bin(project_id: str, *, path: str | None = None) -> dict[str, Any]:
    with transaction(path) as db:
        _require_project_row(db, project_id)
        return _ensure_master_bin_in_tx(db, project_id)


def media_pool_list(project_id: str, *, path: str | None = None) -> dict[str, Any]:
    with connect(path) as db:
        _require_project_row(db, project_id)
        bin_rows = db.execute(
            """
            SELECT id, project_id, parent_id, name, is_master, sort_order, created, updated
            FROM project_bins
            WHERE project_id = ?
            ORDER BY is_master DESC, sort_order ASC, LOWER(name) ASC, created ASC
            """,
            (project_id,),
        ).fetchall()
        asset_rows = db.execute(
            """
            SELECT id, project_id, bin_id, kind, label, filename, source_key,
                   file_json, meta_json, created, updated
            FROM project_media_assets
            WHERE project_id = ?
            ORDER BY updated DESC, LOWER(label) ASC, id ASC
            """,
            (project_id,),
        ).fetchall()
    return {
        "bins": [_bin_row_to_dict(r) for r in bin_rows],
        "assets": [_media_asset_row_to_dict(r) for r in asset_rows],
    }


def media_pool_create_bin(
    project_id: str,
    name: str,
    *,
    parent_id: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    cleaned = _validate_bin_name(name)
    if cleaned.lower() == MASTER_BIN_NAME.lower():
        raise ValueError(f"'{MASTER_BIN_NAME}' is reserved for the root project bin.")
    with transaction(path) as db:
        _require_project_row(db, project_id)
        master = _ensure_master_bin_in_tx(db, project_id)
        resolved_parent = str(parent_id or "").strip() or master["id"]
        parent_row = db.execute(
            "SELECT id FROM project_bins WHERE id = ? AND project_id = ?",
            (resolved_parent, project_id),
        ).fetchone()
        if parent_row is None:
            raise LookupError(f"Parent bin {resolved_parent!r} not found.")
        dup = db.execute(
            """
            SELECT id FROM project_bins
            WHERE project_id = ? AND COALESCE(parent_id, '') = COALESCE(?, '') AND LOWER(name) = LOWER(?)
            LIMIT 1
            """,
            (project_id, resolved_parent, cleaned),
        ).fetchone()
        if dup is not None:
            raise ValueError(f"A bin named '{cleaned}' already exists in this parent bin.")
        max_order_row = db.execute(
            "SELECT COALESCE(MAX(sort_order), 0) AS m FROM project_bins WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        sort_order = int(max_order_row["m"] or 0) + 1
        now = time.time()
        bin_id = _new_pool_id("bin")
        db.execute(
            """
            INSERT INTO project_bins (id, project_id, parent_id, name, is_master, sort_order, created, updated)
            VALUES (?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (bin_id, project_id, resolved_parent, cleaned, sort_order, now, now),
        )
    return {
        "id": bin_id,
        "project_id": project_id,
        "parent_id": resolved_parent,
        "name": cleaned,
        "is_master": False,
        "sort_order": sort_order,
        "created": now,
        "updated": now,
    }


def media_pool_rename_bin(
    project_id: str,
    bin_id: str,
    new_name: str,
    *,
    path: str | None = None,
) -> dict[str, Any]:
    cleaned = _validate_bin_name(new_name)
    if cleaned.lower() == MASTER_BIN_NAME.lower():
        raise ValueError(f"'{MASTER_BIN_NAME}' is reserved for the root project bin.")
    bid = str(bin_id or "").strip()
    if not bid:
        raise ValueError("bin_id is required.")
    with transaction(path) as db:
        _require_project_row(db, project_id)
        row = db.execute(
            """
            SELECT id, project_id, parent_id, name, is_master, sort_order, created, updated
            FROM project_bins
            WHERE id = ? AND project_id = ?
            """,
            (bid, project_id),
        ).fetchone()
        if row is None:
            raise LookupError(f"Bin {bid!r} not found.")
        if bool(row["is_master"]):
            raise ValueError(f"The '{MASTER_BIN_NAME}' bin cannot be renamed.")
        dup = db.execute(
            """
            SELECT id FROM project_bins
            WHERE project_id = ? AND COALESCE(parent_id, '') = COALESCE(?, '')
              AND LOWER(name) = LOWER(?) AND id != ?
            LIMIT 1
            """,
            (project_id, row["parent_id"], cleaned, bid),
        ).fetchone()
        if dup is not None:
            raise ValueError(f"A bin named '{cleaned}' already exists in this parent bin.")
        now = time.time()
        db.execute(
            "UPDATE project_bins SET name = ?, updated = ? WHERE id = ? AND project_id = ?",
            (cleaned, now, bid, project_id),
        )
        updated_row = db.execute(
            """
            SELECT id, project_id, parent_id, name, is_master, sort_order, created, updated
            FROM project_bins
            WHERE id = ? AND project_id = ?
            """,
            (bid, project_id),
        ).fetchone()
    return _bin_row_to_dict(updated_row)


def media_pool_nest_bin(
    project_id: str,
    bin_id: str,
    parent_id: str | None = None,
    *,
    path: str | None = None,
) -> dict[str, Any]:
    bid = str(bin_id or "").strip()
    if not bid:
        raise ValueError("bin_id is required.")
    with transaction(path) as db:
        _require_project_row(db, project_id)
        master = _ensure_master_bin_in_tx(db, project_id)
        row = db.execute(
            """
            SELECT id, project_id, parent_id, name, is_master, sort_order, created, updated
            FROM project_bins
            WHERE id = ? AND project_id = ?
            """,
            (bid, project_id),
        ).fetchone()
        if row is None:
            raise LookupError(f"Bin {bid!r} not found.")
        if bool(row["is_master"]):
            raise ValueError(f"The '{MASTER_BIN_NAME}' bin cannot be nested under another bin.")
        resolved_parent = str(parent_id or "").strip() or master["id"]
        if resolved_parent == bid:
            raise ValueError("A bin cannot be nested inside itself.")
        all_rows = db.execute(
            "SELECT id, parent_id FROM project_bins WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        parent_map = {r["id"]: r["parent_id"] for r in all_rows}
        if resolved_parent not in parent_map:
            raise LookupError(f"Target parent bin {resolved_parent!r} not found.")
        cursor_id: str | None = resolved_parent
        seen: set[str] = set()
        while cursor_id:
            if cursor_id == bid:
                raise ValueError("Cannot nest a bin inside one of its own descendants.")
            if cursor_id in seen:
                break
            seen.add(cursor_id)
            cursor_id = parent_map.get(cursor_id)
        dup = db.execute(
            """
            SELECT id FROM project_bins
            WHERE project_id = ? AND COALESCE(parent_id, '') = COALESCE(?, '')
              AND LOWER(name) = LOWER(?) AND id != ?
            LIMIT 1
            """,
            (project_id, resolved_parent, row["name"], bid),
        ).fetchone()
        if dup is not None:
            raise ValueError(f"A bin named '{row['name']}' already exists in the target parent bin.")
        now = time.time()
        db.execute(
            "UPDATE project_bins SET parent_id = ?, updated = ? WHERE id = ? AND project_id = ?",
            (resolved_parent, now, bid, project_id),
        )
        updated_row = db.execute(
            """
            SELECT id, project_id, parent_id, name, is_master, sort_order, created, updated
            FROM project_bins
            WHERE id = ? AND project_id = ?
            """,
            (bid, project_id),
        ).fetchone()
    return _bin_row_to_dict(updated_row)


def media_pool_delete_bin(
    project_id: str,
    bin_id: str,
    *,
    path: str | None = None,
) -> dict[str, Any]:
    bid = str(bin_id or "").strip()
    if not bid:
        raise ValueError("bin_id is required.")
    with transaction(path) as db:
        _require_project_row(db, project_id)
        master = _ensure_master_bin_in_tx(db, project_id)
        row = db.execute(
            "SELECT id, parent_id, is_master FROM project_bins WHERE id = ? AND project_id = ?",
            (bid, project_id),
        ).fetchone()
        if row is None:
            raise LookupError(f"Bin {bid!r} not found.")
        if bool(row["is_master"]):
            raise ValueError(f"The '{MASTER_BIN_NAME}' bin cannot be deleted.")
        now = time.time()
        moved_cur = db.execute(
            "UPDATE project_media_assets SET bin_id = ?, updated = ? WHERE project_id = ? AND bin_id = ?",
            (master["id"], now, project_id, bid),
        )
        moved_assets = int(moved_cur.rowcount or 0)
        reparent_target = row["parent_id"] or master["id"]
        if reparent_target == bid:
            reparent_target = master["id"]
        db.execute(
            "UPDATE project_bins SET parent_id = ?, updated = ? WHERE project_id = ? AND parent_id = ?",
            (reparent_target, now, project_id, bid),
        )
        db.execute(
            "DELETE FROM project_bins WHERE id = ? AND project_id = ?",
            (bid, project_id),
        )
    return {
        "deleted_bin_id": bid,
        "moved_to_bin_id": master["id"],
        "moved_assets": moved_assets,
    }


def media_pool_upsert_assets(
    project_id: str,
    assets: list[dict[str, Any]],
    *,
    bin_id: str | None = None,
    overwrite_bin: bool = False,
    path: str | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(assets, list):
        raise ValueError("assets must be a list.")
    results: list[dict[str, Any]] = []
    with transaction(path) as db:
        _require_project_row(db, project_id)
        master = _ensure_master_bin_in_tx(db, project_id)
        default_bin_id = str(bin_id or "").strip() or master["id"]
        if default_bin_id != master["id"]:
            check = db.execute(
                "SELECT id FROM project_bins WHERE id = ? AND project_id = ?",
                (default_bin_id, project_id),
            ).fetchone()
            if check is None:
                raise LookupError(f"Bin {default_bin_id!r} not found.")
        now = time.time()
        for raw in assets:
            if not isinstance(raw, dict):
                continue
            kind = _validate_media_kind(raw.get("kind"))
            filename = str(raw.get("filename") or "").strip()
            label = str(raw.get("label") or filename or "Untitled asset").strip()
            source_key = str(raw.get("source_key") or "").strip()
            file_obj = validate_media_pool_file_ref(raw.get("file"))
            meta_obj = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
            req_bin_id = str(raw.get("bin_id") or "").strip() or default_bin_id
            if req_bin_id not in (master["id"], default_bin_id):
                check_bin = db.execute(
                    "SELECT id FROM project_bins WHERE id = ? AND project_id = ?",
                    (req_bin_id, project_id),
                ).fetchone()
                if check_bin is None:
                    req_bin_id = default_bin_id
            file_json = _encode_json(file_obj)
            meta_json = _encode_json(meta_obj)

            existing = None
            raw_id = str(raw.get("id") or "").strip()
            if raw_id:
                existing = db.execute(
                    """
                    SELECT id, project_id, bin_id, kind, label, filename, source_key,
                           file_json, meta_json, created, updated
                    FROM project_media_assets
                    WHERE id = ? AND project_id = ?
                    """,
                    (raw_id, project_id),
                ).fetchone()
                if existing is None:
                    owner = db.execute(
                        "SELECT project_id FROM project_media_assets WHERE id = ?",
                        (raw_id,),
                    ).fetchone()
                    if owner is not None and owner["project_id"] != project_id:
                        raise MediaPoolConflictError(
                            f"Asset id {raw_id!r} belongs to another project."
                        )
            if existing is None and source_key:
                existing = db.execute(
                    """
                    SELECT id, project_id, bin_id, kind, label, filename, source_key,
                           file_json, meta_json, created, updated
                    FROM project_media_assets
                    WHERE project_id = ? AND source_key = ?
                    LIMIT 1
                    """,
                    (project_id, source_key),
                ).fetchone()

            if existing is not None:
                target_bin = req_bin_id if overwrite_bin else (existing["bin_id"] or req_bin_id)
                db.execute(
                    """
                    UPDATE project_media_assets
                    SET bin_id = ?, kind = ?, label = ?, filename = ?, source_key = ?,
                        file_json = ?, meta_json = ?, updated = ?
                    WHERE id = ? AND project_id = ?
                    """,
                    (
                        target_bin,
                        kind,
                        label,
                        filename,
                        source_key,
                        file_json,
                        meta_json,
                        now,
                        existing["id"],
                        project_id,
                    ),
                )
                results.append(
                    {
                        "id": existing["id"],
                        "project_id": project_id,
                        "bin_id": target_bin,
                        "kind": kind,
                        "label": label,
                        "filename": filename,
                        "source_key": source_key,
                        "file": file_obj,
                        "meta": meta_obj,
                        "created": float(existing["created"]),
                        "updated": now,
                    }
                )
            else:
                asset_id = raw_id or _new_pool_id("mpa")
                db.execute(
                    """
                    INSERT INTO project_media_assets
                        (id, project_id, bin_id, kind, label, filename, source_key,
                         file_json, meta_json, created, updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        asset_id,
                        project_id,
                        req_bin_id,
                        kind,
                        label,
                        filename,
                        source_key,
                        file_json,
                        meta_json,
                        now,
                        now,
                    ),
                )
                results.append(
                    {
                        "id": asset_id,
                        "project_id": project_id,
                        "bin_id": req_bin_id,
                        "kind": kind,
                        "label": label,
                        "filename": filename,
                        "source_key": source_key,
                        "file": file_obj,
                        "meta": meta_obj,
                        "created": now,
                        "updated": now,
                    }
                )
    return results


def media_pool_move_assets(
    project_id: str,
    asset_ids: list[str],
    bin_id: str,
    *,
    path: str | None = None,
) -> dict[str, Any]:
    cleaned_ids = [str(aid).strip() for aid in (asset_ids or []) if isinstance(aid, str) and aid.strip()]
    if not cleaned_ids:
        raise ValueError("Provide at least one asset_id to move.")
    target_bin = str(bin_id or "").strip()
    if not target_bin:
        raise ValueError("Target bin_id is required.")
    with transaction(path) as db:
        _require_project_row(db, project_id)
        bin_row = db.execute(
            "SELECT id FROM project_bins WHERE id = ? AND project_id = ?",
            (target_bin, project_id),
        ).fetchone()
        if bin_row is None:
            raise LookupError(f"Bin {target_bin!r} not found.")
        now = time.time()
        placeholders = ",".join("?" for _ in cleaned_ids)
        cur = db.execute(
            f"""
            UPDATE project_media_assets
            SET bin_id = ?, updated = ?
            WHERE project_id = ? AND id IN ({placeholders})
            """,
            (target_bin, now, project_id, *cleaned_ids),
        )
        moved_count = int(cur.rowcount or 0)
    return {"moved_count": moved_count, "bin_id": target_bin, "asset_ids": cleaned_ids}


def media_pool_delete_asset(
    project_id: str,
    asset_id: str,
    *,
    path: str | None = None,
) -> bool:
    aid = str(asset_id or "").strip()
    if not aid:
        raise ValueError("asset_id is required.")
    with transaction(path) as db:
        _require_project_row(db, project_id)
        cur = db.execute(
            "DELETE FROM project_media_assets WHERE id = ? AND project_id = ?",
            (aid, project_id),
        )
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Shared duplicate content_hash helper
# ---------------------------------------------------------------------------

def compute_content_hash(title: str, sequence: str, boxes: list[dict[str, Any]] | None) -> str:
    norm_title = " ".join(str(title or "").strip().lower().split())
    box_sig = []
    for box in boxes or []:
        if isinstance(box, dict):
            box_sig.append(
                [
                    str(box.get("id", "")),
                    str(box.get("prompt", "")).strip(),
                    int(box.get("frames", 0) or 0),
                ]
            )
    payload = json.dumps(
        [norm_title, str(sequence or ""), len(box_sig), box_sig],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Studio meta flag helpers
# ---------------------------------------------------------------------------

def meta_get(key: str, default: str | None = None, *, path: str | None = None) -> str | None:
    with connect(path) as db:
        row = db.execute("SELECT value FROM studio_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else default


def meta_set(key: str, value: str, *, path: str | None = None) -> None:
    with transaction(path) as db:
        db.execute(
            "INSERT OR REPLACE INTO studio_meta (key, value) VALUES (?, ?)",
            (str(key), str(value)),
        )


# ---------------------------------------------------------------------------
# Cross-project generation history (generation_history + FTS5)
# ---------------------------------------------------------------------------

def generation_history_id(sequence: str, created: str) -> str:
    return f"{str(sequence or '').strip()}::{str(created or '').strip()}"


def _parse_created_ts(created: str) -> float:
    text = str(created or "").strip()
    if not text:
        return 0.0
    try:
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return float(dt.timestamp())
    except (ValueError, TypeError, OverflowError):
        return 0.0


def _normalize_str_list(items: Any) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return []
    out: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text:
            out.append(text)
    return out


def _normalize_loras(items: Any) -> list[Any]:
    if not isinstance(items, (list, tuple)):
        return []
    out: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            cleaned: dict[str, Any] = {"name": name}
            if item.get("strength") is not None:
                try:
                    cleaned["strength"] = float(item["strength"])
                except (TypeError, ValueError):
                    pass
            out.append(cleaned)
        else:
            text = str(item or "").strip()
            if text:
                out.append(text)
    return out


def _loras_search_text(loras: list[Any]) -> str:
    parts: list[str] = []
    for item in loras:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            if name:
                parts.append(name)
        else:
            text = str(item or "").strip()
            if text:
                parts.append(text)
    return " ".join(parts)


def _media_view_ref(rel_path: str, created: str) -> dict[str, Any] | None:
    cleaned = str(rel_path or "").replace("\\", "/").strip("/")
    if not cleaned:
        return None
    if "/" in cleaned:
        subfolder, filename = cleaned.rsplit("/", 1)
    else:
        subfolder, filename = "", cleaned
    if not filename:
        return None
    return {"filename": filename, "subfolder": subfolder, "type": "output", "v": created}


def _generation_history_fts_upsert_in_tx(
    db: sqlite3.Connection,
    history_id: str,
    *,
    description: str,
    seed: str,
    sequence: str,
    project_title: str,
    box_id: str,
    models_text: str,
    loras_text: str,
    tag: str,
) -> None:
    existing = db.execute(
        "SELECT fts_rowid FROM generation_history_fts_map WHERE history_id = ?",
        (history_id,),
    ).fetchone()
    if existing is not None:
        db.execute(
            "DELETE FROM generation_history_fts WHERE rowid = ?",
            (int(existing["fts_rowid"]),),
        )
        db.execute(
            "DELETE FROM generation_history_fts_map WHERE history_id = ?",
            (history_id,),
        )
    cur = db.execute(
        """
        INSERT INTO generation_history_fts (
            history_id, description, seed, sequence, project_title, box_id, models, loras, tag
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            history_id,
            description,
            seed,
            sequence,
            project_title,
            box_id,
            models_text,
            loras_text,
            tag,
        ),
    )
    db.execute(
        "INSERT OR REPLACE INTO generation_history_fts_map (history_id, fts_rowid) VALUES (?, ?)",
        (history_id, int(cur.lastrowid)),
    )


def _upsert_generation_history_in_tx(db: sqlite3.Connection, record: dict[str, Any], now: float) -> str:
    sequence = str(record.get("sequence") or "").strip()
    created = str(record.get("created") or "").strip()
    if not sequence or not created:
        raise ValueError("generation_history record requires non-empty sequence and created")
    hid = str(record.get("id") or "").strip() or generation_history_id(sequence, created)
    project_id = str(record.get("project_id") or "").strip()
    project_title = str(record.get("project_title") or "").strip()
    box_id = str(record.get("box_id") or "").strip()
    kind = str(record.get("kind") or "box").strip() or "box"
    created_ts = (
        float(record["created_ts"])
        if isinstance(record.get("created_ts"), (int, float))
        else _parse_created_ts(created)
    )
    description = str(record.get("description") or "")
    raw_seed = record.get("seed")
    seed = "" if raw_seed is None else str(raw_seed).strip()
    thumb_path = str(record.get("thumb_path") or "").replace("\\", "/").strip("/")
    video_path = str(record.get("video_path") or "").replace("\\", "/").strip("/")
    take_folder = str(record.get("take_folder") or "").replace("\\", "/").strip("/")
    models = _normalize_str_list(record.get("models"))
    loras = _normalize_loras(record.get("loras"))
    models_json = _encode_json(models)
    loras_json = _encode_json(loras)
    width = int(record.get("width") or 0)
    height = int(record.get("height") or 0)
    frames = int(record.get("frames") or 0)
    try:
        fps = float(record.get("fps") or 0.0)
    except (TypeError, ValueError):
        fps = 0.0
    try:
        rating = max(0, min(5, int(record.get("rating") or 0)))
    except (TypeError, ValueError):
        rating = 0
    tag = str(record.get("tag") or "").strip()

    db.execute(
        """
        INSERT INTO generation_history (
            id, sequence, project_id, project_title, box_id, kind, created, created_ts,
            description, seed, thumb_path, video_path, take_folder, models_json, loras_json,
            width, height, frames, fps, rating, tag, updated
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            sequence = excluded.sequence,
            project_id = CASE WHEN excluded.project_id != '' THEN excluded.project_id ELSE generation_history.project_id END,
            project_title = CASE WHEN excluded.project_title != '' THEN excluded.project_title ELSE generation_history.project_title END,
            box_id = CASE WHEN excluded.box_id != '' THEN excluded.box_id ELSE generation_history.box_id END,
            kind = excluded.kind,
            created = excluded.created,
            created_ts = excluded.created_ts,
            description = CASE WHEN excluded.description != '' THEN excluded.description ELSE generation_history.description END,
            seed = CASE WHEN excluded.seed != '' THEN excluded.seed ELSE generation_history.seed END,
            thumb_path = CASE WHEN excluded.thumb_path != '' OR excluded.take_folder != generation_history.take_folder THEN excluded.thumb_path ELSE generation_history.thumb_path END,
            video_path = CASE WHEN excluded.video_path != '' OR excluded.take_folder != generation_history.take_folder THEN excluded.video_path ELSE generation_history.video_path END,
            take_folder = excluded.take_folder,
            models_json = CASE WHEN excluded.models_json != '[]' THEN excluded.models_json ELSE generation_history.models_json END,
            loras_json = CASE WHEN excluded.loras_json != '[]' THEN excluded.loras_json ELSE generation_history.loras_json END,
            width = CASE WHEN excluded.width > 0 THEN excluded.width ELSE generation_history.width END,
            height = CASE WHEN excluded.height > 0 THEN excluded.height ELSE generation_history.height END,
            frames = CASE WHEN excluded.frames > 0 THEN excluded.frames ELSE generation_history.frames END,
            fps = CASE WHEN excluded.fps > 0 THEN excluded.fps ELSE generation_history.fps END,
            rating = CASE WHEN excluded.rating > 0 OR excluded.tag != '' THEN excluded.rating ELSE generation_history.rating END,
            tag = CASE WHEN excluded.tag != '' OR excluded.rating > 0 THEN excluded.tag ELSE generation_history.tag END,
            updated = excluded.updated
        """,
        (
            hid, sequence, project_id, project_title, box_id, kind, created, created_ts,
            description, seed, thumb_path, video_path, take_folder, models_json, loras_json,
            width, height, frames, fps, rating, tag, now,
        ),
    )
    row = db.execute(
        """
        SELECT description, seed, sequence, project_title, box_id, models_json, loras_json, tag
        FROM generation_history WHERE id = ?
        """,
        (hid,),
    ).fetchone()
    if row is not None:
        row_models = json.loads(row["models_json"] or "[]")
        row_loras = json.loads(row["loras_json"] or "[]")
        _generation_history_fts_upsert_in_tx(
            db,
            hid,
            description=row["description"] or "",
            seed=row["seed"] or "",
            sequence=row["sequence"] or "",
            project_title=row["project_title"] or "",
            box_id=row["box_id"] or "",
            models_text=" ".join(str(m) for m in row_models),
            loras_text=_loras_search_text(row_loras),
            tag=row["tag"] or "",
        )
    return hid


def generation_history_upsert(record: dict[str, Any], *, path: str | None = None) -> str:
    now = time.time()
    with transaction(path) as db:
        return _upsert_generation_history_in_tx(db, record, now)


def generation_history_upsert_many(records: list[dict[str, Any]], *, path: str | None = None) -> int:
    if not records:
        return 0
    now = time.time()
    count = 0
    with transaction(path) as db:
        for record in records:
            if not isinstance(record, dict):
                continue
            seq = str(record.get("sequence") or "").strip()
            created = str(record.get("created") or "").strip()
            if not seq or not created:
                continue
            _upsert_generation_history_in_tx(db, record, now)
            count += 1
    return count


def generation_history_update_mark(
    sequence: str,
    created: str,
    rating: int,
    tag: str,
    *,
    path: str | None = None,
) -> bool:
    hid = generation_history_id(sequence, created)
    clamped_rating = max(0, min(5, int(rating or 0)))
    cleaned_tag = str(tag or "").strip()
    now = time.time()
    with transaction(path) as db:
        cur = db.execute(
            """
            UPDATE generation_history
            SET rating = ?, tag = ?, updated = ?
            WHERE id = ?
            """,
            (clamped_rating, cleaned_tag, now, hid),
        )
        if cur.rowcount <= 0:
            return False
        row = db.execute(
            """
            SELECT description, seed, sequence, project_title, box_id, models_json, loras_json, tag
            FROM generation_history WHERE id = ?
            """,
            (hid,),
        ).fetchone()
        if row is not None:
            row_models = json.loads(row["models_json"] or "[]")
            row_loras = json.loads(row["loras_json"] or "[]")
            _generation_history_fts_upsert_in_tx(
                db,
                hid,
                description=row["description"] or "",
                seed=row["seed"] or "",
                sequence=row["sequence"] or "",
                project_title=row["project_title"] or "",
                box_id=row["box_id"] or "",
                models_text=" ".join(str(m) for m in row_models),
                loras_text=_loras_search_text(row_loras),
                tag=row["tag"] or "",
            )
        return True


def _delete_generation_history_ids_in_tx(db: sqlite3.Connection, history_ids: list[str]) -> int:
    deleted = 0
    for hid in history_ids:
        existing = db.execute(
            "SELECT fts_rowid FROM generation_history_fts_map WHERE history_id = ?",
            (hid,),
        ).fetchone()
        if existing is not None:
            db.execute(
                "DELETE FROM generation_history_fts WHERE rowid = ?",
                (int(existing["fts_rowid"]),),
            )
            db.execute(
                "DELETE FROM generation_history_fts_map WHERE history_id = ?",
                (hid,),
            )
        cur = db.execute("DELETE FROM generation_history WHERE id = ?", (hid,))
        deleted += max(0, cur.rowcount)
    return deleted


def generation_history_delete_entries(
    sequence: str,
    *,
    created_ids: list[str] | tuple[str, ...] = (),
    take_folders: list[str] | tuple[str, ...] = (),
    path: str | None = None,
) -> int:
    seq = str(sequence or "").strip()
    if not seq:
        return 0
    ids_to_delete: set[str] = set()
    for created in created_ids or ():
        c = str(created or "").strip()
        if c:
            ids_to_delete.add(generation_history_id(seq, c))
    norm_folders = [
        str(folder or "").replace("\\", "/").strip("/")
        for folder in (take_folders or ())
        if str(folder or "").strip()
    ]
    if not ids_to_delete and not norm_folders:
        return 0
    with transaction(path) as db:
        if norm_folders:
            placeholders = ",".join("?" for _ in norm_folders)
            rows = db.execute(
                f"""
                SELECT id FROM generation_history
                WHERE LOWER(TRIM(sequence)) = LOWER(TRIM(?))
                  AND take_folder IN ({placeholders})
                """,
                [seq, *norm_folders],
            ).fetchall()
            for row in rows:
                ids_to_delete.add(str(row["id"]))
        if not ids_to_delete:
            return 0
        return _delete_generation_history_ids_in_tx(db, sorted(ids_to_delete))


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _encode_history_cursor(created_ts: float, history_id: str) -> str:
    raw = json.dumps([float(created_ts), str(history_id)], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_history_cursor(cursor: str) -> tuple[float, str]:
    text = str(cursor or "").strip()
    if not text:
        raise ValueError("Empty cursor")
    pad = "=" * ((4 - len(text) % 4) % 4)
    try:
        decoded = json.loads(base64.urlsafe_b64decode(text + pad).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid generation history cursor.") from exc
    if (
        not isinstance(decoded, list)
        or len(decoded) != 2
        or isinstance(decoded[0], bool)
        or not isinstance(decoded[0], (int, float))
        or not math.isfinite(decoded[0])
        or not isinstance(decoded[1], str)
    ):
        raise ValueError("Invalid generation history cursor.")
    return float(decoded[0]), decoded[1]


def _serialize_history_row(row: sqlite3.Row) -> dict[str, Any]:
    created = row["created"] or ""
    seed_text = row["seed"] or ""
    seed_val: int | str | None = None
    if seed_text:
        if seed_text.lstrip("-").isdigit():
            try:
                seed_val = int(seed_text)
            except ValueError:
                seed_val = seed_text
        else:
            seed_val = seed_text
    models = json.loads(row["models_json"] or "[]")
    loras = json.loads(row["loras_json"] or "[]")
    generation: dict[str, Any] = {}
    if row["width"]:
        generation["width"] = int(row["width"])
    if row["height"]:
        generation["height"] = int(row["height"])
    if row["frames"]:
        generation["frames"] = int(row["frames"])
    if row["fps"]:
        generation["fps"] = float(row["fps"])
    if models:
        generation["models"] = models
    if loras:
        generation["loras"] = loras
    thumb_path = row["thumb_path"] or ""
    video_path = row["video_path"] or ""
    return {
        "id": row["id"],
        "sequence": row["sequence"],
        "project_id": row["project_id"] or "",
        "project_title": row["project_title"] or "",
        "box_id": row["box_id"] or "",
        "kind": row["kind"] or "box",
        "created": created,
        "description": row["description"] or "",
        "seed": seed_val,
        "seed_text": seed_text,
        "thumb_path": thumb_path,
        "video_path": video_path,
        "take_folder": row["take_folder"] or "",
        "thumb": _media_view_ref(thumb_path, created),
        "video": _media_view_ref(video_path, created),
        "models": models,
        "loras": loras,
        "generation": generation,
        "rating": int(row["rating"] or 0),
        "tag": row["tag"] or "",
    }


def generation_history_query(
    *,
    q: str = "",
    project_id: str = "",
    sequence: str = "",
    box_id: str = "",
    min_rating: int = 0,
    model: str = "",
    limit: int = 50,
    cursor: str = "",
    path: str | None = None,
) -> dict[str, Any]:
    clamped_limit = max(1, min(200, int(limit)))
    clamped_rating = max(0, min(5, int(min_rating or 0)))
    q_text = str(q or "").strip()
    pid = str(project_id or "").strip()
    seq = str(sequence or "").strip()
    bid = str(box_id or "").strip()
    model_filter = str(model or "").strip().lower()
    cursor_pair = _decode_history_cursor(cursor) if str(cursor or "").strip() else None

    with connect(path) as db:
        from_clause = "FROM generation_history gh"
        where_parts: list[str] = []
        params: list[Any] = []

        if q_text:
            match_expr = sanitize_fts_query(q_text)
            if match_expr:
                from_clause += " JOIN generation_history_fts fts ON fts.history_id = gh.id"
                where_parts.append("generation_history_fts MATCH ?")
                params.append(match_expr)
            else:
                like_q = f"%{_escape_like(q_text.lower())}%"
                where_parts.append(
                    "(LOWER(gh.description) LIKE ? ESCAPE '\\' OR LOWER(gh.seed) LIKE ? ESCAPE '\\' OR LOWER(gh.tag) LIKE ? ESCAPE '\\')"
                )
                params.extend([like_q, like_q, like_q])

        if pid:
            proj_row = db.execute(
                "SELECT sequence FROM projects WHERE id = ?",
                (pid,),
            ).fetchone()
            proj_seq = str(proj_row["sequence"] or "").strip() if proj_row is not None else ""
            if proj_seq:
                where_parts.append("(gh.project_id = ? OR LOWER(TRIM(gh.sequence)) = LOWER(TRIM(?)))")
                params.extend([pid, proj_seq])
            else:
                where_parts.append("gh.project_id = ?")
                params.append(pid)

        if seq:
            where_parts.append("LOWER(TRIM(gh.sequence)) = LOWER(TRIM(?))")
            params.append(seq)

        if bid:
            where_parts.append("gh.box_id = ?")
            params.append(bid)

        if clamped_rating > 0:
            where_parts.append("gh.rating >= ?")
            params.append(clamped_rating)

        if model_filter:
            like_model = f"%{_escape_like(model_filter)}%"
            where_parts.append("(LOWER(gh.models_json) LIKE ? ESCAPE '\\' OR LOWER(gh.loras_json) LIKE ? ESCAPE '\\')")
            params.extend([like_model, like_model])

        base_where = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""
        try:
            total_row = db.execute(
                f"SELECT COUNT(*) AS cnt {from_clause}{base_where}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row is not None else 0

            page_where_parts = list(where_parts)
            page_params = list(params)
            if cursor_pair is not None:
                c_ts, c_id = cursor_pair
                page_where_parts.append("(gh.created_ts < ? OR (gh.created_ts = ? AND gh.id < ?))")
                page_params.extend([c_ts, c_ts, c_id])
            page_where = (" WHERE " + " AND ".join(page_where_parts)) if page_where_parts else ""
            page_params.append(clamped_limit + 1)
            rows = db.execute(
                f"""
                SELECT gh.* {from_clause}{page_where}
                ORDER BY gh.created_ts DESC, gh.id DESC
                LIMIT ?
                """,
                page_params,
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if q_text and _is_fts_query_syntax_error(exc):
                return {"ok": True, "items": [], "next_cursor": None, "total": 0}
            raise

        has_more = len(rows) > clamped_limit
        page_rows = rows[:clamped_limit]
        items = [_serialize_history_row(r) for r in page_rows]
        next_cursor = (
            _encode_history_cursor(page_rows[-1]["created_ts"], page_rows[-1]["id"])
            if has_more and page_rows
            else None
        )
        return {
            "ok": True,
            "items": items,
            "next_cursor": next_cursor,
            "total": total,
        }

