"""Redacted diagnostics collector and bounded in-memory log ring buffer for H3 Continuity Studio."""

from __future__ import annotations

from collections import deque
import datetime
import json
import logging
import os
from pathlib import Path
import platform
import re
import sqlite3
import sys
import threading
from typing import Any

SCHEMA = "h3c-diagnostics-bundle-1"
DEFAULT_LOG_CAPACITY = 250
DEFAULT_LOG_LIMIT = 200
_MAX_MESSAGE_LEN = 1200
_MAX_EXC_LEN = 2000
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

# Sensitive dictionary keys whose values must never be exported in diagnostics.
_SECRET_KEY_NAMES = frozenset({
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "auth_token",
    "token",
    "secret",
    "secret_key",
    "password",
    "passwd",
    "authorization",
    "credential",
    "credentials",
    "private_key",
    "x-api-key",
    "openai_api_key",
    "anthropic_api_key",
    "gemini_api_key",
})

_PROMPT_KEY_NAMES = frozenset({
    "prompt",
    "negative_prompt",
    "still_prompt",
    "compiled_prompt",
    "raw_prompt",
    "prompt_spec",
    "positive_prompt",
    "system_prompt",
    "user_prompt",
    "dialogue",
    "story",
    "premise",
    "idea",
    "logline",
    "summary",
    "notes",
    "guide",
    "script",
    "lyrics",
    "caption",
    "beat",
    "beats",
    "story_settings",
    "story_settings_json",
    "timeline_json",
    "workflow_snapshot_json",
    "graph_json",
    "base_timeline_json",
})

_PATH_KEY_NAMES = frozenset({
    "path",
    "filepath",
    "file_path",
    "db_path",
    "root",
    "directory",
    "dir",
    "output_dir",
    "input_dir",
    "temp_dir",
    "cwd",
    "home",
})

# Regexes for redacting secrets, tokens, absolute filesystem paths, and inline prompt literals.
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_URL_USERINFO_RE = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)([^\s/@?#]+@)")
_KNOWN_API_KEY_RE = re.compile(
    r"\b(?:"
    r"sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{12,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|hf_[A-Za-z0-9]{16,}"
    r"|xox[baprs]-[A-Za-z0-9-]{12,}"
    r"|r8_[A-Za-z0-9]{16,}"
    r"|gsk_[A-Za-z0-9]{16,}"
    r"|pplx-[A-Za-z0-9]{16,}"
    r")\b"
)
_KV_SECRET_RE = re.compile(
    r"""(?i)(?<!\w)(["']?)(x[_-]?api[_-]?key|api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|secret[_-]?key|secret|password|passwd|authorization|private[_-]?key)\1"""
    r"""(\s*[:=]\s*)(?!(?:Bearer|Basic)\s+)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;}\]]+)"""
)
_KV_PROMPT_RE = re.compile(
    r"""(?i)(?<!\w)(["']?)(negative_prompt|still_prompt|compiled_prompt|raw_prompt|positive_prompt|system_prompt|user_prompt|prompt)\1"""
    r"""(\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
)
# file:// URIs (quoted with possible spaces, or unquoted).
_QUOTED_FILE_URI_RE = re.compile(r"""(?i)(["'])file://[^"'\r\n]+?\1""")
_FILE_URI_RE = re.compile(r"""(?i)\bfile://[^\s"'<>|;,)}\]]+""")
# Quoted Windows/Unix absolute filesystem paths (may contain spaces, e.g. tracebacks or JSON strings).
_QUOTED_WIN_PATH_RE = re.compile(
    r"""(["'])(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+[\\/])[^"'\r\n]+?\1"""
)
_QUOTED_UNIX_PATH_RE = re.compile(
    r"""(["'])/(?:Users|home|root|tmp|var|opt|etc|mnt|srv|app|Volumes|private|usr|Library|System|proc|sys|dev|run)(?:/[^"'\r\n]*)\1"""
)
# Windows drive paths (e.g. C:\Users\alice\file.txt or C:/Users/alice/file.txt) and UNC paths.
_WIN_PATH_RE = re.compile(r"(?<!\w)(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+[\\/])[^\s\"'<>|;,)}\]]+")
# Unix absolute filesystem paths under common OS roots (avoids clobbering /h3c/... routes or URLs).
_UNIX_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.:/])"
    r"/(?:Users|home|root|tmp|var|opt|etc|mnt|srv|app|Volumes|private|usr|Library|System|proc|sys|dev|run)"
    r"(?:/[^\s\"'<>|;,)}\]]+)+"
)


def _dynamic_path_roots() -> tuple[str, ...]:
    """Collect runtime home and ComfyUI folder_paths root directories for path redaction."""
    candidates: list[str] = []
    try:
        home = os.path.expanduser("~")
        if isinstance(home, str) and home and home != "~":
            candidates.append(home)
    except Exception:
        pass

    fp = sys.modules.get("folder_paths")
    if fp is not None:
        for attr in (
            "get_system_user_directory",
            "get_input_directory",
            "get_output_directory",
            "get_temp_directory",
        ):
            fn = getattr(fp, attr, None)
            if callable(fn):
                try:
                    val = fn()
                    if isinstance(val, str) and val:
                        candidates.append(val)
                except Exception:
                    pass
        base_path = getattr(fp, "base_path", None)
        if isinstance(base_path, str) and base_path:
            candidates.append(base_path)

    roots: set[str] = set()
    for raw in candidates:
        cleaned = raw.rstrip("/\\")
        if len(cleaned) < 3 or cleaned in ("/", "\\"):
            continue
        roots.add(cleaned)
        if "\\" in cleaned:
            roots.add(cleaned.replace("\\", "/"))
    return tuple(sorted(roots, key=len, reverse=True))


def _redact_dynamic_roots(text: str) -> str:
    roots = _dynamic_path_roots()
    if not roots:
        return text
    out = text
    for root in roots:
        if root not in out:
            continue
        escaped = re.escape(root)
        out = re.sub(r"""(["'])""" + escaped + r"""(?:[\\/][^"'\r\n]*)?\1""", r"\1[REDACTED_PATH]\1", out)
        out = re.sub(escaped + r"""(?:[\\/][^\s"'<>|;,)}\]]*)?""", "[REDACTED_PATH]", out)
    return out


def redact_text(text: str) -> str:
    """Redact API keys, bearer tokens, URL credentials, absolute filesystem paths, and inline prompt literals."""
    if not isinstance(text, str) or not text:
        return "" if text is None else str(text)
    out = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    out = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", out)
    out = _KNOWN_API_KEY_RE.sub("[REDACTED_KEY]", out)
    out = _KV_SECRET_RE.sub(r"\1\2\1\3[REDACTED]", out)
    out = _KV_PROMPT_RE.sub(r"\1\2\1\3[REDACTED_PROMPT]", out)
    out = _QUOTED_FILE_URI_RE.sub(r"\1[REDACTED_PATH]\1", out)
    out = _FILE_URI_RE.sub("[REDACTED_PATH]", out)
    out = _redact_dynamic_roots(out)
    out = _QUOTED_WIN_PATH_RE.sub(r"\1[REDACTED_PATH]\1", out)
    out = _QUOTED_UNIX_PATH_RE.sub(r"\1[REDACTED_PATH]\1", out)
    out = _WIN_PATH_RE.sub("[REDACTED_PATH]", out)
    out = _UNIX_PATH_RE.sub("[REDACTED_PATH]", out)
    return out


def redact_value(value: Any, *, key_name: str = "") -> Any:
    """Recursively redact sensitive keys, prompt fields, paths, and tokens from a JSON-like structure."""
    lower_key = key_name.lower() if isinstance(key_name, str) else ""
    if lower_key in _SECRET_KEY_NAMES:
        return "[REDACTED]"
    if lower_key in _PROMPT_KEY_NAMES:
        return "[REDACTED_PROMPT]"
    if lower_key in _PATH_KEY_NAMES and isinstance(value, str):
        return "[REDACTED_PATH]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact_value(v, key_name=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(str(value))


class DiagnosticsLogHandler(logging.Handler):
    """Thread-safe bounded ring buffer capturing recent h3_continuity warnings and errors."""

    def __init__(self, *, max_records: int = DEFAULT_LOG_CAPACITY, level: int = logging.WARNING) -> None:
        super().__init__(level=level)
        self._lock = threading.Lock()
        self._records: deque[dict[str, Any]] = deque(maxlen=max(1, int(max_records)))

    @property
    def max_records(self) -> int:
        return self._records.maxlen or 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        redacted_msg = redact_text(message)
        if len(redacted_msg) > _MAX_MESSAGE_LEN:
            redacted_msg = redacted_msg[:_MAX_MESSAGE_LEN] + "…"

        exc_text: str | None = None
        if record.exc_info:
            try:
                formatter = self.formatter or logging.Formatter()
                raw_exc = formatter.formatException(record.exc_info)
                redacted_exc = redact_text(raw_exc)
                if len(redacted_exc) > _MAX_EXC_LEN:
                    redacted_exc = redacted_exc[:_MAX_EXC_LEN] + "…"
                exc_text = redacted_exc
            except Exception:
                exc_text = "[unavailable]"

        ts = datetime.datetime.fromtimestamp(record.created, tz=datetime.timezone.utc).isoformat()
        entry: dict[str, Any] = {
            "timestamp": ts,
            "level": record.levelname,
            "logger": record.name,
            "message": redacted_msg,
        }
        if exc_text:
            entry["exc_text"] = exc_text

        with self._lock:
            self._records.append(entry)

    def snapshot(self, limit: int | None = None) -> list[dict[str, Any]]:
        if limit is not None and limit <= 0:
            return []
        with self._lock:
            items = list(self._records)
        if limit is not None:
            items = items[-limit:]
        return [dict(item) for item in items]

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


_HANDLER_LOCK = threading.Lock()
_INSTALLED_HANDLERS: dict[str, DiagnosticsLogHandler] = {}


def install_log_handler(
    logger_name: str = "h3_continuity",
    *,
    max_records: int = DEFAULT_LOG_CAPACITY,
    level: int = logging.WARNING,
) -> DiagnosticsLogHandler:
    """Attach a bounded DiagnosticsLogHandler once per target logger hierarchy."""
    target_logger = logging.getLogger(logger_name)
    with _HANDLER_LOCK:
        handler = _INSTALLED_HANDLERS.get(logger_name)
        if handler is None:
            handler = DiagnosticsLogHandler(max_records=max_records, level=level)
            _INSTALLED_HANDLERS[logger_name] = handler
        if handler not in target_logger.handlers:
            target_logger.addHandler(handler)
        return handler


def get_recent_logs(
    limit: int | None = DEFAULT_LOG_LIMIT,
    *,
    logger_name: str = "h3_continuity",
) -> list[dict[str, Any]]:
    """Return recent redacted log entries captured in the in-memory ring buffer."""
    with _HANDLER_LOCK:
        handler = _INSTALLED_HANDLERS.get(logger_name)
    if handler is None:
        return []
    return handler.snapshot(limit=limit)


def clear_recent_logs(*, logger_name: str = "h3_continuity") -> None:
    """Clear the in-memory diagnostics log ring buffer."""
    with _HANDLER_LOCK:
        handler = _INSTALLED_HANDLERS.get(logger_name)
    if handler is not None:
        handler.clear()


def _probe_versions() -> dict[str, Any]:
    versions: dict[str, Any] = {
        "python": platform.python_version(),
        "platform": sys.platform,
        "torch": "unavailable",
        "cuda": "unavailable",
        "cuda_available": False,
        "cuda_device_count": 0,
        "av": "unavailable",
        "comfyui": "unavailable",
        "sqlite": sqlite3.sqlite_version,
    }

    try:
        import torch  # type: ignore[import-not-found]

        torch_ver = getattr(torch, "__version__", None)
        if isinstance(torch_ver, str) and torch_ver:
            versions["torch"] = torch_ver
        cuda_ver = getattr(getattr(torch, "version", None), "cuda", None)
        if isinstance(cuda_ver, str) and cuda_ver:
            versions["cuda"] = cuda_ver
        cuda_mod = getattr(torch, "cuda", None)
        if cuda_mod is not None:
            is_avail = getattr(cuda_mod, "is_available", None)
            if callable(is_avail):
                avail = bool(is_avail())
                versions["cuda_available"] = avail
                if avail:
                    count_fn = getattr(cuda_mod, "device_count", None)
                    if callable(count_fn):
                        versions["cuda_device_count"] = int(count_fn())
    except Exception:
        pass

    try:
        import av  # type: ignore[import-not-found]

        av_ver = getattr(av, "__version__", None)
        if isinstance(av_ver, str) and av_ver:
            versions["av"] = av_ver
    except Exception:
        pass

    for mod_name, attr_name in (
        ("comfyui_version", "__version__"),
        ("comfy.version", "__version__"),
        ("comfy", "__version__"),
    ):
        try:
            mod = __import__(mod_name, fromlist=[attr_name])
            ver = getattr(mod, attr_name, None)
            if isinstance(ver, str) and ver.strip():
                versions["comfyui"] = ver.strip()
                break
        except Exception:
            continue

    return versions


def _probe_delivery_capabilities() -> dict[str, Any]:
    try:
        from . import delivery

        probe = getattr(delivery, "probe_capabilities", None)
        if not callable(probe):
            return {"available": False, "status": "unavailable"}
        return probe()
    except Exception as exc:
        return {
            "available": False,
            "status": "unavailable",
            "error": redact_text(f"{type(exc).__name__}: {exc}"),
        }


def _open_readonly_sqlite(db_file: str) -> sqlite3.Connection:
    uri = Path(db_file).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=2000")
    except BaseException:
        try:
            conn.close()
        except Exception:
            pass
        raise
    return conn


def _probe_sqlite_health() -> dict[str, Any]:
    try:
        from . import studio_db
    except Exception as exc:
        return {
            "status": "unavailable",
            "error_code": "module_unavailable",
            "error": redact_text(f"{type(exc).__name__}: {exc}"),
        }

    schema_expected = getattr(studio_db, "SCHEMA_VERSION", None)
    try:
        target = studio_db.db_path()
    except OSError as exc:
        return {
            "status": "error",
            "exists": False,
            "schema_version_expected": schema_expected,
            "error_code": "storage_io_error",
            "error": redact_text(f"{type(exc).__name__}: {exc}"),
        }
    except Exception as exc:
        return {
            "status": "error",
            "exists": False,
            "schema_version_expected": schema_expected,
            "error_code": "db_path_error",
            "error": redact_text(f"{type(exc).__name__}: {exc}"),
        }

    db_filename = os.path.basename(target) if isinstance(target, str) else "studio.sqlite3"
    result: dict[str, Any] = {
        "db_filename": db_filename,
        "schema_version_expected": schema_expected,
        "exists": False,
        "size_bytes": None,
        "user_version": None,
        "journal_mode": None,
        "integrity_check": None,
    }

    try:
        if not os.path.isfile(target):
            result["status"] = "missing"
            return result
        result["exists"] = True
        result["size_bytes"] = os.path.getsize(target)
    except OSError as exc:
        result["status"] = "error"
        result["error_code"] = "storage_io_error"
        result["error"] = redact_text(f"{type(exc).__name__}: {exc}")
        return result

    conn: sqlite3.Connection | None = None
    try:
        conn = _open_readonly_sqlite(target)
        uv_row = conn.execute("PRAGMA user_version").fetchone()
        if uv_row is not None:
            result["user_version"] = int(uv_row[0])
        jm_row = conn.execute("PRAGMA journal_mode").fetchone()
        if jm_row is not None:
            result["journal_mode"] = str(jm_row[0])
        ic_rows = conn.execute("PRAGMA quick_check(10)").fetchall()
        ic_messages = [redact_text(str(row[0])) for row in ic_rows[:10]]
        result["integrity_check"] = ic_messages[0] if len(ic_messages) == 1 else ic_messages
        result["status"] = "ok" if ic_messages == ["ok"] else "degraded"
    except sqlite3.Error as exc:
        classified = studio_db.classify_sqlite_error(exc)
        result["status"] = "error"
        result["error_code"] = classified.code
        result["error"] = redact_text(classified.message)
    except OSError as exc:
        result["status"] = "error"
        result["error_code"] = "storage_io_error"
        result["error"] = redact_text(f"{type(exc).__name__}: {exc}")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    return result


def _summarize_timeline_structure(timeline_json: str) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "timeline_version": None,
        "requires": [],
        "box_count": 0,
        "bridge_count": 0,
        "audio_track_count": 0,
        "audio_clip_count": 0,
        "video_layer_count": 0,
        "has_story": False,
        "has_bible": False,
        "has_scene_map": False,
    }
    if not isinstance(timeline_json, str) or not timeline_json.strip():
        return summary
    try:
        data = json.loads(timeline_json)
    except Exception:
        summary["parse_error"] = True
        return summary
    if not isinstance(data, dict):
        return summary

    summary["timeline_version"] = data.get("version")
    requires = data.get("requires")
    if isinstance(requires, list):
        summary["requires"] = [str(item) for item in requires if isinstance(item, str)][:20]
    boxes = data.get("boxes")
    if isinstance(boxes, list):
        summary["box_count"] = len(boxes)
        summary["video_layer_count"] = sum(
            len(box["layers"])
            for box in boxes
            if isinstance(box, dict) and isinstance(box.get("layers"), list)
        )
        summary["has_scene_map"] = any(
            isinstance(box, dict) and bool(box.get("scene_map"))
            for box in boxes
        )
    bridges = data.get("bridges")
    if isinstance(bridges, list):
        summary["bridge_count"] = len(bridges)
    tracks = data.get("tracks")
    if isinstance(tracks, list):
        summary["audio_track_count"] = sum(
            1 for track in tracks if isinstance(track, dict) and track.get("type") == "audio"
        )
    audio_clips = data.get("audio_clips")
    if isinstance(audio_clips, list):
        summary["audio_clip_count"] = len(audio_clips)
    summary["has_story"] = bool(data.get("story"))
    summary["has_bible"] = bool(data.get("bible"))
    return summary


def _collect_project_summary(project_id: str | None) -> dict[str, Any] | None:
    if not project_id or not isinstance(project_id, str):
        return None
    cleaned = project_id.strip()
    if not cleaned:
        return None
    if not _PROJECT_ID_RE.fullmatch(cleaned) or cleaned in (".", "..") or cleaned.endswith("."):
        return {"id": "[INVALID_PROJECT_ID]", "status": "invalid_id"}

    try:
        from . import studio_db

        target = studio_db.db_path()
    except Exception as exc:
        return {
            "id": cleaned,
            "status": "error",
            "error_code": "storage_io_error",
            "error": redact_text(f"{type(exc).__name__}: {exc}"),
        }

    if not os.path.isfile(target):
        return {"id": cleaned, "status": "db_missing"}

    conn: sqlite3.Connection | None = None
    try:
        conn = _open_readonly_sqlite(target)
        row = conn.execute(
            "SELECT id, revision, box_count, duration_s, timeline_json, created, updated "
            "FROM projects WHERE id = ?",
            (cleaned,),
        ).fetchone()
        if row is None:
            return {"id": cleaned, "status": "not_found"}

        cp_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM project_checkpoints WHERE project_id = ?",
            (cleaned,),
        ).fetchone()
        checkpoint_count = int(cp_row["cnt"]) if cp_row is not None else 0

        summary: dict[str, Any] = {
            "id": str(row["id"]),
            "status": "ok",
            "revision": int(row["revision"]),
            "box_count": int(row["box_count"]),
            "duration_s": float(row["duration_s"]),
            "checkpoint_count": checkpoint_count,
            "created": row["created"],
            "updated": row["updated"],
            "structure": _summarize_timeline_structure(row["timeline_json"]),
        }
        return summary
    except sqlite3.Error as exc:
        classified = studio_db.classify_sqlite_error(exc)
        return {
            "id": cleaned,
            "status": "error",
            "error_code": classified.code,
            "error": redact_text(classified.message),
        }
    except OSError as exc:
        return {
            "id": cleaned,
            "status": "error",
            "error_code": "storage_io_error",
            "error": redact_text(f"{type(exc).__name__}: {exc}"),
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def format_diagnostics_filename(generated_at: str | None = None) -> str:
    """Build a safe timestamped attachment filename for a diagnostics bundle."""
    stamp = ""
    if isinstance(generated_at, str) and generated_at:
        try:
            dt = datetime.datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
            stamp = dt.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        except ValueError:
            stamp = ""
    if not stamp:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"h3c-diagnostics-{stamp}.json"


def collect_diagnostics_bundle(
    project_id: str | None = None,
    *,
    log_limit: int = DEFAULT_LOG_LIMIT,
) -> dict[str, Any]:
    """Collect a redacted support diagnostics bundle suitable for JSON download."""
    generated_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    bundle: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": generated_at,
        "versions": _probe_versions(),
        "delivery_capabilities": _probe_delivery_capabilities(),
        "sqlite": _probe_sqlite_health(),
        "project": _collect_project_summary(project_id),
        "recent_logs": get_recent_logs(limit=log_limit),
    }
    return redact_value(bundle)
