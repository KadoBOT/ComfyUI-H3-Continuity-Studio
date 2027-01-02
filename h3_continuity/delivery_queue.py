"""Persistent server-side sequential delivery render queue for H3 Continuity Studio."""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Callable, Iterable

from . import delivery, studio_db

logger = logging.getLogger(__name__)

VALID_STATES = frozenset({"queued", "running", "succeeded", "failed", "cancelled"})
ACTIVE_STATES = frozenset({"queued", "running"})
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})
RETRYABLE_STATES = frozenset({"failed", "cancelled"})
VALID_QUALITIES = frozenset({"master", "draft"})
DEFAULT_FULL_VIDEO_CRF = 18
INTERRUPTED_ON_RESTART_MESSAGE = "Interrupted on server restart. Retry this job to encode it again."
MAX_RETAINED_TERMINAL_PER_SEQUENCE = 50
_SUMMARY_COLUMNS = (
    "id, sequence, state, quality, delivery_spec_json, output_json, "
    "error, cancel_requested, created, updated, started, finished"
)
_FULL_COLUMNS = f"{_SUMMARY_COLUMNS}, request_json"


class DeliveryQueueError(ValueError):
    """Structured error raised by delivery render queue storage and validation."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message or code)
        self.code = code
        self.status = status
        self.details = details


def _encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _decode_json(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def public_summary(row: dict[str, Any]) -> dict[str, Any]:
    """Build a public delivery queue job summary (omits large raw request_json timeline payload)."""
    spec = _decode_json(row.get("delivery_spec_json"), {})
    if not isinstance(spec, dict):
        spec = {}
    output = _decode_json(row.get("output_json"), None)
    if output is not None and not isinstance(output, dict):
        output = None
    return {
        "id": row["id"],
        "sequence": row["sequence"],
        "state": row["state"],
        "quality": row.get("quality") or "master",
        "delivery_spec": spec,
        "output": output,
        "error": str(row.get("error") or ""),
        "cancel_requested": bool(row.get("cancel_requested")),
        "created": float(row["created"]),
        "updated": float(row["updated"]),
        "started": float(row["started"]) if row.get("started") is not None else None,
        "finished": float(row["finished"]) if row.get("finished") is not None else None,
    }


def _validate_single_job_payload(
    raw_job: Any,
    *,
    defaults: dict[str, Any] | None = None,
    check_available: bool = True,
) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    """Validate and normalize one delivery job payload.

    Returns `(sequence, quality, request_body, normalized_delivery_spec)`.
    """
    if not isinstance(raw_job, dict):
        raise DeliveryQueueError(
            "invalid_delivery_spec",
            "Each delivery queue job must be a JSON object.",
            status=400,
        )
    merged: dict[str, Any] = {}
    if isinstance(defaults, dict):
        for key, val in defaults.items():
            if key not in ("jobs", "auto_start", "start"):
                merged[key] = val
    for key, val in raw_job.items():
        if key not in ("jobs", "auto_start", "start"):
            merged[key] = val

    seq_raw = merged.get("name") or merged.get("sequence")
    if not isinstance(seq_raw, str) or not seq_raw.strip():
        raise DeliveryQueueError(
            "invalid_delivery_spec",
            "Delivery queue job requires a non-empty sequence 'name'.",
            status=400,
        )
    sequence = seq_raw.strip()
    merged["name"] = sequence

    quality = str(merged.get("quality") or "master").strip().lower()
    if quality not in VALID_QUALITIES:
        raise DeliveryQueueError(
            "invalid_delivery_spec",
            f"Delivery queue quality must be 'master' or 'draft', got {quality!r}.",
            status=400,
        )
    merged["quality"] = quality

    try:
        color_match = merged.get("color_match")
        if color_match is not None and color_match != "":
            cm = str(color_match).strip().lower()
            if cm not in ("off", "scene_lock", "seam_grade"):
                raise ValueError(
                    f"Unknown color_match {color_match!r}; choose one of 'off', 'scene_lock', 'seam_grade'."
                )
        for bool_field in ("declick_seams", "balance_clips"):
            if bool_field in merged and merged[bool_field] is not None and not isinstance(merged[bool_field], bool):
                raise ValueError(f"{bool_field} must be a boolean.")
        spec = delivery.resolve_delivery_spec(
            merged,
            default_crf=DEFAULT_FULL_VIDEO_CRF,
            check_available=check_available,
        )
    except (ValueError, TypeError) as exc:
        raise DeliveryQueueError("invalid_delivery_spec", str(exc), status=400) from exc

    return sequence, quality, merged, spec


def _prune_terminal_rows_in_tx(db, sequence: str) -> int:
    rows = db.execute(
        """
        SELECT id FROM delivery_queue_jobs
        WHERE sequence = ? AND state IN ('succeeded', 'failed', 'cancelled')
        ORDER BY COALESCE(finished, updated, created) DESC, created DESC, rowid DESC
        """,
        (sequence,),
    ).fetchall()
    if len(rows) <= MAX_RETAINED_TERMINAL_PER_SEQUENCE:
        return 0
    to_delete = [row["id"] for row in rows[MAX_RETAINED_TERMINAL_PER_SEQUENCE:]]
    placeholders = ",".join("?" for _ in to_delete)
    db.execute(f"DELETE FROM delivery_queue_jobs WHERE id IN ({placeholders})", to_delete)
    return len(to_delete)


def enqueue_jobs(
    body: dict[str, Any],
    *,
    check_available: bool = True,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """Validate and atomically enqueue one or more delivery jobs into SQLite."""
    if not isinstance(body, dict):
        raise DeliveryQueueError(
            "invalid_delivery_spec",
            "Delivery queue request must be a JSON object.",
            status=400,
        )

    if "jobs" in body:
        raw_jobs = body.get("jobs")
        if not isinstance(raw_jobs, list) or not raw_jobs:
            raise DeliveryQueueError(
                "invalid_delivery_spec",
                "'jobs' must be a non-empty list of delivery job objects.",
                status=400,
            )
        validated = [
            _validate_single_job_payload(item, defaults=body, check_available=check_available)
            for item in raw_jobs
        ]
    else:
        validated = [
            _validate_single_job_payload(body, defaults=None, check_available=check_available)
        ]

    base_now = time.time()
    created_ids: list[str] = []
    with studio_db.transaction(db_path) as db:
        for idx, (sequence, quality, request_body, spec) in enumerate(validated):
            job_id = uuid.uuid4().hex[:16]
            stamp = base_now + idx * 1e-6
            db.execute(
                """
                INSERT INTO delivery_queue_jobs (
                    id, sequence, state, quality, request_json, delivery_spec_json,
                    output_json, error, cancel_requested, created, updated, started, finished
                ) VALUES (?, ?, 'queued', ?, ?, ?, NULL, '', 0, ?, ?, NULL, NULL)
                """,
                (
                    job_id,
                    sequence,
                    quality,
                    _encode_json(request_body),
                    _encode_json(spec),
                    stamp,
                    stamp,
                ),
            )
            created_ids.append(job_id)

        placeholders = ",".join("?" for _ in created_ids)
        rows = db.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id IN ({placeholders}) ORDER BY created ASC, rowid ASC",
            created_ids,
        ).fetchall()
    return [public_summary(dict(row)) for row in rows]


def get_job(
    job_id: str,
    *,
    include_request: bool = False,
    db_path: str | None = None,
) -> dict[str, Any] | None:
    """Fetch a single delivery queue job summary by ID."""
    if not isinstance(job_id, str) or not job_id.strip():
        return None
    columns = _FULL_COLUMNS if include_request else _SUMMARY_COLUMNS
    with studio_db.connect(db_path) as db:
        row = db.execute(
            f"SELECT {columns} FROM delivery_queue_jobs WHERE id = ?",
            (job_id.strip(),),
        ).fetchone()
    if row is None:
        return None
    data = dict(row)
    summary = public_summary(data)
    if include_request:
        summary["request"] = _decode_json(data.get("request_json"), {})
    return summary


def _build_list_jobs_query(
    *,
    sequence: str | None = None,
    state: str | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if sequence is not None and str(sequence).strip():
        clauses.append("sequence = ?")
        params.append(str(sequence).strip())
    if state is not None and str(state).strip():
        st = str(state).strip().lower()
        if st not in VALID_STATES:
            raise DeliveryQueueError(
                "invalid_state",
                f"Unknown delivery queue state {state!r}; choose one of {', '.join(sorted(VALID_STATES))}.",
                status=400,
            )
        clauses.append("state = ?")
        params.append(st)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs {where} "
        "ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END ASC, "
        "CASE WHEN state IN ('running', 'queued') THEN created END ASC, "
        "COALESCE(finished, updated, created) DESC, rowid DESC"
    )
    return sql, params


def list_jobs(
    *,
    sequence: str | None = None,
    state: str | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """List delivery queue jobs ordered with active/queued jobs first (FIFO), then terminal jobs (newest first)."""
    sql, params = _build_list_jobs_query(sequence=sequence, state=state)
    with studio_db.connect(db_path) as db:
        rows = db.execute(sql, params).fetchall()
    return [public_summary(dict(row)) for row in rows]


def has_queued_jobs(
    *,
    sequence: str | None = None,
    db_path: str | None = None,
) -> bool:
    """Return True if at least one queued delivery job exists (optionally scoped to `sequence`)."""
    if sequence is not None and str(sequence).strip():
        sql = "SELECT 1 FROM delivery_queue_jobs WHERE state = 'queued' AND sequence = ? LIMIT 1"
        params: tuple[Any, ...] = (str(sequence).strip(),)
    else:
        sql = "SELECT 1 FROM delivery_queue_jobs WHERE state = 'queued' LIMIT 1"
        params = ()
    with studio_db.connect(db_path) as db:
        row = db.execute(sql, params).fetchone()
    return row is not None


def recover_interrupted_jobs(*, db_path: str | None = None) -> list[dict[str, Any]]:
    """Transition any jobs left in 'running' state on startup to 'failed' so users can retry them."""
    now = time.time()
    with studio_db.transaction(db_path) as db:
        rows = db.execute(
            "SELECT id, sequence FROM delivery_queue_jobs WHERE state = 'running' ORDER BY created ASC"
        ).fetchall()
        if not rows:
            return []
        ids = [row["id"] for row in rows]
        sequences = {row["sequence"] for row in rows}
        placeholders = ",".join("?" for _ in ids)
        db.execute(
            f"""
            UPDATE delivery_queue_jobs
            SET state = 'failed',
                error = ?,
                cancel_requested = 0,
                updated = ?,
                finished = ?
            WHERE id IN ({placeholders})
            """,
            [INTERRUPTED_ON_RESTART_MESSAGE, now, now, *ids],
        )
        for seq in sequences:
            _prune_terminal_rows_in_tx(db, seq)
        updated_rows = db.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id IN ({placeholders}) ORDER BY created ASC",
            ids,
        ).fetchall()
    return [public_summary(dict(row)) for row in updated_rows]


def claim_next_queued_job(
    *,
    sequence: str | None = None,
    sequences: Iterable[str] | None = None,
    db_path: str | None = None,
) -> dict[str, Any] | None:
    """Atomically claim the oldest queued job and transition it to 'running'."""
    now = time.time()
    seq_filter: list[str] | None = None
    if sequence is not None and str(sequence).strip():
        seq_filter = [str(sequence).strip()]
    elif sequences is not None:
        cleaned = [str(s).strip() for s in sequences if s is not None and str(s).strip()]
        if not cleaned:
            return None
        seq_filter = sorted(set(cleaned))

    with studio_db.transaction(db_path) as db:
        if seq_filter is not None:
            placeholders = ",".join("?" for _ in seq_filter)
            row = db.execute(
                f"""
                SELECT id FROM delivery_queue_jobs
                WHERE state = 'queued' AND sequence IN ({placeholders})
                ORDER BY created ASC, rowid ASC
                LIMIT 1
                """,
                seq_filter,
            ).fetchone()
        else:
            row = db.execute(
                """
                SELECT id FROM delivery_queue_jobs
                WHERE state = 'queued'
                ORDER BY created ASC, rowid ASC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        job_id = row["id"]
        db.execute(
            """
            UPDATE delivery_queue_jobs
            SET state = 'running',
                error = '',
                cancel_requested = 0,
                started = ?,
                updated = ?,
                finished = NULL
            WHERE id = ? AND state = 'queued'
            """,
            (now, now, job_id),
        )
        updated = db.execute(
            f"SELECT {_FULL_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
    if updated is None:
        return None
    data = dict(updated)
    summary = public_summary(data)
    summary["request"] = _decode_json(data.get("request_json"), {})
    return summary


def complete_job(
    job_id: str,
    *,
    state: str,
    output: dict[str, Any] | None = None,
    error: str = "",
    db_path: str | None = None,
) -> dict[str, Any]:
    """Transition a running job to a terminal state ('succeeded', 'failed', or 'cancelled')."""
    if state not in TERMINAL_STATES:
        raise DeliveryQueueError("invalid_state", f"Invalid terminal state: {state!r}.", status=400)
    now = time.time()
    with studio_db.transaction(db_path) as db:
        row = db.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            raise DeliveryQueueError("job_not_found", f"Delivery queue job {job_id!r} not found.", status=404)
        output_json = _encode_json(output) if output is not None else None
        db.execute(
            """
            UPDATE delivery_queue_jobs
            SET state = ?,
                output_json = ?,
                error = ?,
                cancel_requested = 0,
                updated = ?,
                finished = ?
            WHERE id = ?
            """,
            (state, output_json, str(error or ""), now, now, job_id),
        )
        _prune_terminal_rows_in_tx(db, row["sequence"])
        updated = db.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
    return public_summary(dict(updated))


def mark_job_cancelled(job_id: str, *, db_path: str | None = None) -> tuple[dict[str, Any], bool]:
    """Cancel a queued job immediately or mark cancel_requested on a running job.

    Returns `(summary, was_running)`.
    """
    now = time.time()
    with studio_db.transaction(db_path) as db:
        row = db.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            raise DeliveryQueueError("job_not_found", f"Delivery queue job {job_id!r} not found.", status=404)
        current_state = row["state"]
        if current_state == "queued":
            db.execute(
                """
                UPDATE delivery_queue_jobs
                SET state = 'cancelled',
                    cancel_requested = 0,
                    error = '',
                    updated = ?,
                    finished = ?
                WHERE id = ?
                """,
                (now, now, job_id),
            )
            _prune_terminal_rows_in_tx(db, row["sequence"])
            updated = db.execute(
                f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            return public_summary(dict(updated)), False
        if current_state == "running":
            db.execute(
                """
                UPDATE delivery_queue_jobs
                SET cancel_requested = 1,
                    updated = ?
                WHERE id = ?
                """,
                (now, job_id),
            )
            updated = db.execute(
                f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            return public_summary(dict(updated)), True
        raise DeliveryQueueError(
            "invalid_state",
            f"Delivery queue job {job_id!r} is already {current_state} and cannot be cancelled.",
            status=409,
        )


def retry_job_record(job_id: str, *, db_path: str | None = None) -> dict[str, Any]:
    """Re-enqueue a failed or cancelled delivery queue job."""
    now = time.time()
    with studio_db.transaction(db_path) as db:
        row = db.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            raise DeliveryQueueError("job_not_found", f"Delivery queue job {job_id!r} not found.", status=404)
        current_state = row["state"]
        if current_state not in RETRYABLE_STATES:
            raise DeliveryQueueError(
                "invalid_state",
                f"Delivery queue job {job_id!r} is {current_state}; only failed or cancelled jobs can be retried.",
                status=409,
            )
        db.execute(
            """
            UPDATE delivery_queue_jobs
            SET state = 'queued',
                output_json = NULL,
                error = '',
                cancel_requested = 0,
                started = NULL,
                finished = NULL,
                updated = ?
            WHERE id = ?
            """,
            (now, job_id),
        )
        updated = db.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
    return public_summary(dict(updated))


def _is_building_status(status: dict[str, Any], *, is_default_mp4: bool) -> bool:
    dv = status.get("delivery_video")
    if isinstance(dv, dict) and dv.get("building"):
        return True
    if is_default_mp4:
        if status.get("full_video_building"):
            return True
        ve = status.get("video_export")
        if isinstance(ve, dict) and ve.get("building"):
            return True
    return False


def _extract_output_from_status(
    status: dict[str, Any],
    *,
    is_default_mp4: bool,
) -> tuple[dict[str, Any] | None, str]:
    """Extract output metadata dict and error string from a finished build/status payload."""
    dv = status.get("delivery_video")
    if not is_default_mp4:
        if isinstance(dv, dict):
            if dv.get("error"):
                return None, str(dv["error"])
            if dv.get("file"):
                return {
                    "kind": "delivery",
                    "file": dv["file"],
                    "stems": dv.get("stems") or [],
                    "subtitles": dv.get("subtitles") or [],
                    "loudness": dv.get("loudness"),
                }, ""
        err = status.get("export_error") or (status.get("video_export") or {}).get("error") or ""
        if err:
            return None, str(err)
        if status.get("full_video"):
            return {
                "kind": "full",
                "file": status["full_video"],
                "stems": [],
                "subtitles": [],
                "loudness": None,
            }, ""
        return None, "Delivery build finished without producing an output file."

    err = status.get("export_error") or (status.get("video_export") or {}).get("error") or ""
    if err:
        return None, str(err)
    if isinstance(status.get("full_video"), dict):
        return {
            "kind": "full",
            "file": status["full_video"],
            "stems": [],
            "subtitles": [],
            "loudness": None,
        }, ""
    if isinstance(dv, dict) and dv.get("file"):
        return {
            "kind": "delivery",
            "file": dv["file"],
            "stems": dv.get("stems") or [],
            "subtitles": dv.get("subtitles") or [],
            "loudness": dv.get("loudness"),
        }, ""
    return None, "Master video build finished without producing an output file."


def _is_job_cancel_requested(job_id: str, *, db_path: str | None = None) -> bool:
    if not isinstance(job_id, str) or not job_id.strip():
        return False
    with studio_db.connect(db_path) as db:
        row = db.execute(
            "SELECT cancel_requested, state FROM delivery_queue_jobs WHERE id = ?",
            (job_id.strip(),),
        ).fetchone()
    if row is None:
        return False
    return bool(row["cancel_requested"]) or row["state"] == "cancelled"


def _extract_output_filenames(output: Any) -> set[str]:
    """Extract video, stem, and subtitle basenames from a persisted delivery queue output dict."""
    names: set[str] = set()
    if not isinstance(output, dict):
        return names

    def _add(val: Any) -> None:
        if isinstance(val, str):
            base = os.path.basename(val.strip())
            if base:
                names.add(base)

    file_ref = output.get("file")
    if isinstance(file_ref, dict):
        _add(file_ref.get("filename") or file_ref.get("file"))
    else:
        _add(file_ref)

    for key in ("stems", "subtitles"):
        items = output.get(key)
        if not isinstance(items, (list, tuple)):
            continue
        for item in items:
            if isinstance(item, dict):
                _add(item.get("file") or item.get("filename"))
                view = item.get("view")
                if isinstance(view, dict):
                    _add(view.get("filename") or view.get("file"))
            else:
                _add(item)
    return names


def _resolve_existing_db_path(db_path: str | None) -> str | None:
    """Return an existing SQLite path without creating a new database file on read-only probes."""
    if db_path is not None:
        return db_path if os.path.isfile(db_path) else None
    try:
        resolved = studio_db.db_path()
    except Exception:
        return None
    return resolved if isinstance(resolved, str) and os.path.isfile(resolved) else None


def pinned_output_files(sequence: str, *, db_path: str | None = None) -> set[str]:
    """Return all video, stem, and subtitle filenames referenced by succeeded queue rows for `sequence`."""
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    resolved = _resolve_existing_db_path(db_path)
    if resolved is None:
        return set()
    try:
        with studio_db.connect(resolved) as db:
            rows = db.execute(
                """
                SELECT output_json FROM delivery_queue_jobs
                WHERE sequence = ? AND state = 'succeeded'
                  AND output_json IS NOT NULL AND output_json != ''
                """,
                (sequence.strip(),),
            ).fetchall()
    except Exception:
        logger.debug("delivery_queue: failed to read pinned outputs for %r", sequence, exc_info=True)
        return set()
    pinned: set[str] = set()
    for row in rows:
        output = _decode_json(row["output_json"], None)
        pinned.update(_extract_output_filenames(output))
    return pinned


def is_cancel_requested(job_id: str, *, db_path: str | None = None) -> bool:
    """Return True if SQLite shows `cancel_requested=1` or `state='cancelled'` for `job_id`."""
    if not isinstance(job_id, str) or not job_id.strip():
        return False
    resolved = _resolve_existing_db_path(db_path)
    if resolved is None:
        return False
    try:
        with studio_db.connect(resolved) as db:
            row = db.execute(
                "SELECT state, cancel_requested FROM delivery_queue_jobs WHERE id = ?",
                (job_id.strip(),),
            ).fetchone()
    except Exception:
        logger.debug("delivery_queue: failed to check cancel_requested for %r", job_id, exc_info=True)
        return False
    if row is None:
        return False
    return bool(row["cancel_requested"]) or row["state"] == "cancelled"


def _default_sequences_root() -> str | None:
    try:
        from . import nodes as continuity

        return continuity.sequences_root()
    except Exception:
        pass
    try:
        import folder_paths

        return os.path.join(folder_paths.get_output_directory(), "h3_sequences")
    except Exception:
        return None


def _resolve_sequence_dir(seq_root: str | None, seq: str) -> str | None:
    if not seq_root or not isinstance(seq, str) or not seq.strip():
        return None
    try:
        from . import store

        return store.sequence_dir(seq_root, seq)
    except ValueError:
        return None
    except Exception:
        cleaned = seq.strip()
        if os.sep in cleaned or (os.altsep and os.altsep in cleaned) or cleaned in (".", ".."):
            return None
        return os.path.join(seq_root, cleaned)


def _matches_sequence_target(
    seq: str,
    *,
    is_path: bool,
    target_norm: str,
    target_real: str | None,
    seq_root: str | None,
) -> bool:
    if not isinstance(seq, str) or not seq.strip():
        return False
    if not is_path:
        return os.path.normcase(seq.strip()) == target_norm
    seq_dir = _resolve_sequence_dir(seq_root, seq)
    if not seq_dir:
        return False
    if os.path.normcase(os.path.normpath(seq_dir)) == target_norm:
        return True
    if target_real is not None:
        try:
            if os.path.normcase(os.path.realpath(seq_dir)) == target_real:
                return True
        except OSError:
            pass
    return False


def has_active_job(
    sequence_or_folder: str,
    *,
    db_path: str | None = None,
    runner: "DeliveryQueueRunner | None" = None,
) -> bool:
    """Return True iff a running delivery job, active runner job, or queued job actively scheduled to drain targets `sequence_or_folder`."""
    if not isinstance(sequence_or_folder, str) or not sequence_or_folder.strip():
        return False

    candidate_seqs: set[str] = set()
    active_runner = runner
    if active_runner is None:
        with _RUNNER_LOCK:
            active_runner = _RUNNER
    runner_draining = False
    run_all = False
    requested_seqs: frozenset[str] = frozenset()
    if active_runner is not None:
        active_seq, runner_running, run_all, requested_seqs, runner_closing = active_runner.active_drain_state()
        if active_seq:
            candidate_seqs.add(active_seq)
        runner_draining = bool(runner_running and not runner_closing and (run_all or requested_seqs))

    with studio_db.connect(db_path) as db:
        if runner_draining:
            rows = db.execute(
                "SELECT DISTINCT sequence, state FROM delivery_queue_jobs WHERE state IN ('queued', 'running')"
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT DISTINCT sequence, state FROM delivery_queue_jobs WHERE state = 'running'"
            ).fetchall()
    for row in rows:
        seq = row["sequence"]
        if not isinstance(seq, str) or not seq.strip():
            continue
        cleaned = seq.strip()
        if row["state"] == "running":
            candidate_seqs.add(cleaned)
        elif runner_draining and (run_all or cleaned in requested_seqs):
            candidate_seqs.add(cleaned)

    if not candidate_seqs:
        return False

    is_path = os.sep in sequence_or_folder or (bool(os.altsep) and os.altsep in sequence_or_folder)
    target_norm = (
        os.path.normcase(os.path.normpath(sequence_or_folder))
        if is_path
        else os.path.normcase(sequence_or_folder.strip())
    )
    target_real = None
    seq_root = None
    if is_path:
        seq_root = _default_sequences_root()
        try:
            target_real = os.path.normcase(os.path.realpath(sequence_or_folder))
        except OSError:
            target_real = None

    for seq in candidate_seqs:
        if _matches_sequence_target(
            seq,
            is_path=is_path,
            target_norm=target_norm,
            target_real=target_real,
            seq_root=seq_root,
        ):
            return True
    return False


def cancel_queued_for_sequence_in_tx(db, sequence: str) -> tuple[list[str], list[dict[str, Any]]]:
    """Cancel any `queued` delivery jobs for `sequence` inside an existing `studio_db` transaction.

    Returns `(cancelled_ids, summaries)` so the caller can emit WebSocket updates after commit.
    """
    if not isinstance(sequence, str) or not sequence.strip():
        return [], []
    seq = sequence.strip()
    now = time.time()
    rows = db.execute(
        "SELECT id FROM delivery_queue_jobs WHERE sequence = ? AND state = 'queued'",
        (seq,),
    ).fetchall()
    if not rows:
        return [], []
    ids = [row["id"] for row in rows]
    placeholders = ",".join("?" for _ in ids)
    db.execute(
        f"""
        UPDATE delivery_queue_jobs
        SET state = 'cancelled',
            cancel_requested = 0,
            error = 'Cancelled because the project was deleted.',
            updated = ?,
            finished = ?
        WHERE id IN ({placeholders})
        """,
        [now, now, *ids],
    )
    updated_rows = db.execute(
        f"SELECT {_SUMMARY_COLUMNS} FROM delivery_queue_jobs WHERE id IN ({placeholders}) ORDER BY created ASC, rowid ASC",
        ids,
    ).fetchall()
    summaries = [public_summary(dict(row)) for row in updated_rows]
    _prune_terminal_rows_in_tx(db, seq)
    return ids, summaries


def emit_job_updates(summaries: list[dict[str, Any]]) -> None:
    """Best-effort broadcast of `h3c-delivery-queue-updated` WebSocket events via the active runner."""
    if not summaries:
        return
    with _RUNNER_LOCK:
        runner = _RUNNER
    if runner is None:
        return
    for summary in summaries:
        runner._emit_updated(summary)


def _default_build_fn(body: dict[str, Any], *, cancelled: threading.Event | None = None) -> dict[str, Any]:
    from . import timeline_node

    return timeline_node.request_video_build(
        body,
        cancelled=cancelled,
        build_cancel=cancelled,
        unique_filename=True,
    )


def _default_status_fn(body: dict[str, Any], *, cancelled: threading.Event | None = None) -> dict[str, Any]:
    from . import timeline_node

    return timeline_node.request_status(body, cancelled=cancelled)


def _default_folder_for_sequence(sequence: str) -> str | None:
    try:
        from . import nodes as continuity, store

        return store.sequence_dir(continuity.sequences_root(), sequence)
    except Exception:
        return None


def _default_wait_fn(folder: str, timeout: float = 0.5) -> None:
    from . import nodes as continuity

    continuity.wait_full_video(folder, timeout=timeout)


def _default_is_building_folder_fn(folder: str) -> bool:
    from . import nodes as continuity

    return bool(continuity.has_active_video_build(folder))


def _default_clear_errors_fn(folder: str) -> None:
    if not isinstance(folder, str) or not folder.strip():
        return
    try:
        from . import nodes as continuity

        continuity.clear_video_build_errors(folder)
    except Exception:
        logger.debug("delivery_queue: failed to clear nodes build errors for %r", folder, exc_info=True)
    try:
        from . import track_output

        track_output.clear_errors(folder)
    except Exception:
        logger.debug("delivery_queue: failed to clear track_output errors for %r", folder, exc_info=True)


class DeliveryQueueRunner:
    """Single-flight sequential background worker for persistent delivery render queue jobs."""

    def __init__(
        self,
        server: Any = None,
        *,
        db_path: str | None = None,
        executor: Any = None,
        build_fn: Callable[..., dict[str, Any]] | None = None,
        status_fn: Callable[..., dict[str, Any]] | None = None,
        wait_fn: Callable[[str, float], None] | None = None,
        is_building_folder_fn: Callable[[str], bool] | None = None,
        folder_fn: Callable[[str], str | None] | None = None,
        clear_errors_fn: Callable[[str], None] | None = None,
        check_available: bool = True,
        cancel_exit_timeout: float = 1.0,
    ) -> None:
        self._server = server
        self._db_path = db_path
        self._executor = executor
        self._build_fn = build_fn or _default_build_fn
        self._status_fn = status_fn or _default_status_fn
        self._wait_fn = wait_fn or _default_wait_fn
        self._is_building_folder_fn = is_building_folder_fn or _default_is_building_folder_fn
        self._folder_fn = folder_fn or _default_folder_for_sequence
        self._clear_errors_fn = clear_errors_fn or _default_clear_errors_fn
        self._check_available = check_available
        self._cancel_exit_timeout = max(0.05, float(cancel_exit_timeout))

        self._state_lock = threading.Lock()
        self._worker_task: asyncio.Task | None = None
        self._active_job_id: str | None = None
        self._active_job_sequence: str | None = None
        self._active_cancel_event: threading.Event | None = None
        self._run_all_sequences = False
        self._requested_sequences: set[str] = set()
        self._intent_generation = 0
        self._closing = False
        self._recovered = False

    def attach_server(self, server: Any) -> None:
        if server is not None:
            self._server = server

    def is_running(self) -> bool:
        with self._state_lock:
            task = self._worker_task
            if task is not None and not task.done():
                return True
            return self._active_job_id is not None

    def active_job_id(self) -> str | None:
        with self._state_lock:
            return self._active_job_id

    def active_job_sequence(self) -> str | None:
        with self._state_lock:
            return self._active_job_sequence

    def active_drain_state(self) -> tuple[str | None, bool, bool, frozenset[str], bool]:
        """Return `(active_sequence, is_running, run_all_sequences, requested_sequences, closing)` atomically."""
        with self._state_lock:
            task = self._worker_task
            running = (task is not None and not task.done()) or self._active_job_id is not None
            return (
                self._active_job_sequence,
                running,
                bool(self._run_all_sequences),
                frozenset(self._requested_sequences),
                bool(self._closing),
            )

    def _emit_updated(self, job: dict[str, Any] | None = None) -> None:
        server = self._server
        if server is None:
            return
        send_sync = getattr(server, "send_sync", None)
        if not callable(send_sync):
            return
        payload: dict[str, Any] = {"running": self.is_running()}
        if job is not None:
            payload["job"] = job
        try:
            send_sync("h3c-delivery-queue-updated", payload)
        except Exception:
            logger.debug("delivery_queue: failed to emit websocket update", exc_info=True)

    async def start(self) -> list[dict[str, Any]]:
        """Recover any interrupted running jobs from a previous server process."""
        self._closing = False
        recovered = await self._run_db(recover_interrupted_jobs, db_path=self._db_path)
        self._recovered = True
        for job in recovered:
            self._emit_updated(job)
        return recovered

    async def close(self) -> None:
        """Signal any active job to cancel and stop the background worker on server shutdown."""
        with self._state_lock:
            self._closing = True
            cancel_ev = self._active_cancel_event
            task = self._worker_task
        if cancel_ev is not None:
            cancel_ev.set()
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=1.5)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                if not task.done():
                    task.cancel()
                    try:
                        await asyncio.wait_for(task, timeout=0.5)
                    except (asyncio.CancelledError, asyncio.TimeoutError):
                        pass
                    except Exception:
                        logger.debug("delivery_queue: worker shutdown error", exc_info=True)
            except Exception:
                logger.debug("delivery_queue: worker shutdown error", exc_info=True)

    async def _run_db(self, fn: Callable, *args, **kwargs):
        loop = asyncio.get_running_loop()
        call = functools.partial(fn, *args, **kwargs)
        return await loop.run_in_executor(self._executor, call)

    async def enqueue_jobs(self, body: dict[str, Any]) -> list[dict[str, Any]]:
        jobs = await self._run_db(
            enqueue_jobs,
            body,
            check_available=self._check_available,
            db_path=self._db_path,
        )
        for job in jobs:
            self._emit_updated(job)
        if body.get("auto_start") or body.get("start"):
            seen: set[str] = set()
            for job in jobs:
                seq = str(job.get("sequence") or "").strip()
                if seq and seq not in seen:
                    seen.add(seq)
                    await self.start_queue(sequence=seq, include_jobs=False)
            if not seen:
                await self.start_queue(include_jobs=False)
        return jobs

    async def list_jobs(
        self,
        *,
        sequence: str | None = None,
        state: str | None = None,
    ) -> list[dict[str, Any]]:
        if not self._recovered:
            await self.start()
        return await self._run_db(list_jobs, sequence=sequence, state=state, db_path=self._db_path)

    async def start_queue(
        self,
        *,
        sequence: str | None = None,
        include_jobs: bool = True,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """Ensure the single sequential background worker is running if queued jobs exist.

        When the worker is already encoding another sequence, accepted start intent for the
        requested sequence (or all sequences when ``sequence`` is ``None``) is preserved so the
        running worker drains those queued jobs sequentially before exiting.
        """
        if not self._recovered:
            await self.start()
        target_seq = str(sequence).strip() if sequence is not None and str(sequence).strip() else None
        loop = asyncio.get_running_loop()
        started = False
        intent_updated = False
        if include_jobs:
            jobs = await self._run_db(list_jobs, sequence=target_seq, db_path=self._db_path)
            has_queued = any(j.get("state") == "queued" for j in jobs)
        else:
            jobs = []
            has_queued = await self._run_db(has_queued_jobs, sequence=target_seq, db_path=self._db_path)
        if has_queued:
            with self._state_lock:
                if not self._closing:
                    if target_seq is None:
                        self._run_all_sequences = True
                    else:
                        self._requested_sequences.add(target_seq)
                    self._intent_generation += 1
                    intent_updated = True
                    if self._worker_task is None or self._worker_task.done():
                        self._worker_task = loop.create_task(self._worker_loop())
                        started = True
        if started or intent_updated:
            self._emit_updated()
        return started, jobs

    async def cancel_job(self, job_id: str) -> dict[str, Any]:
        summary, was_running = await self._run_db(
            mark_job_cancelled,
            job_id,
            db_path=self._db_path,
        )
        if was_running:
            with self._state_lock:
                if self._active_job_id == job_id and self._active_cancel_event is not None:
                    self._active_cancel_event.set()
        self._emit_updated(summary)
        return summary

    async def retry_job(self, job_id: str, *, auto_start: bool = False) -> dict[str, Any]:
        summary = await self._run_db(
            retry_job_record,
            job_id,
            db_path=self._db_path,
        )
        seq = str(summary.get("sequence") or "").strip() or None
        if seq:
            folder = self._folder_fn(seq)
            if folder:
                self._clear_errors_fn(folder)
        self._emit_updated(summary)
        if auto_start:
            await self.start_queue(sequence=seq, include_jobs=False)
        return summary

    async def wait_idle(self, timeout: float | None = None) -> None:
        """Wait for the active worker task to drain all queued jobs (useful in tests)."""
        deadline = None if timeout is None else (time.monotonic() + timeout)
        while True:
            with self._state_lock:
                task = self._worker_task
            if task is None or task.done():
                return
            if deadline is None:
                await task
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                await asyncio.wait_for(asyncio.shield(task), timeout=remaining)

    def _wait_for_cancelled_build_exit(self, folder: str) -> None:
        """Wait briefly for a cooperatively cancelled background encode thread to exit and clean up."""
        deadline = time.monotonic() + self._cancel_exit_timeout
        while self._is_building_folder_fn(folder):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._wait_fn(folder, min(0.05, remaining))

    def _execute_one_job_sync(
        self,
        job: dict[str, Any],
        cancel_event: threading.Event,
    ) -> tuple[str, dict[str, Any] | None, str]:
        """Run one delivery job synchronously in a worker thread, waiting for any background encode thread."""
        request_body = dict(job.get("request") or {})
        spec = job.get("delivery_spec") or {}
        is_default_mp4 = bool(spec.get("is_default_mp4", False))
        sequence = str(job.get("sequence") or request_body.get("name") or "")
        folder = self._folder_fn(sequence) if sequence else None

        # Wait if a prior single-flight encode on this sequence is still finishing.
        if folder and self._is_building_folder_fn(folder):
            while self._is_building_folder_fn(folder):
                if cancel_event.is_set() or self._closing:
                    return "cancelled", None, ""
                self._wait_fn(folder, 0.1)

        job_id = str(job.get("id") or "")
        if cancel_event.is_set() or self._closing or (job_id and is_cancel_requested(job_id, db_path=self._db_path)):
            cancel_event.set()
            return "cancelled", None, ""

        try:
            result = self._build_fn(request_body, cancelled=cancel_event)
        except Exception as exc:
            if cancel_event.is_set() or type(exc).__name__ == "RequestCancelled":
                return "cancelled", None, ""
            return "failed", None, str(exc)

        if not isinstance(result, dict):
            return "failed", None, "Delivery build returned an invalid response."
        if result.get("ok") is False:
            if cancel_event.is_set():
                return "cancelled", None, ""
            return "failed", None, str(result.get("error") or "Delivery build failed.")

        final_status = result
        if _is_building_status(result, is_default_mp4=is_default_mp4):
            # Wait sequentially for the background ffmpeg thread to exit before starting any next job.
            if folder:
                while self._is_building_folder_fn(folder):
                    if cancel_event.is_set() or self._closing:
                        cancel_event.set()
                        self._wait_for_cancelled_build_exit(folder)
                        return "cancelled", None, ""
                    self._wait_fn(folder, 0.1)
            else:
                if cancel_event.is_set() or self._closing:
                    return "cancelled", None, ""
                time.sleep(0.05)

            if cancel_event.is_set() or self._closing:
                return "cancelled", None, ""

            try:
                polled = self._status_fn(request_body, cancelled=cancel_event)
                if isinstance(polled, dict) and polled.get("ok") is not False:
                    final_status = polled
                elif isinstance(polled, dict) and polled.get("error"):
                    return "failed", None, str(polled["error"])
            except Exception as exc:
                if cancel_event.is_set() or type(exc).__name__ == "RequestCancelled":
                    return "cancelled", None, ""
                return "failed", None, str(exc)

        if cancel_event.is_set() or self._closing:
            return "cancelled", None, ""

        output, err = _extract_output_from_status(final_status, is_default_mp4=is_default_mp4)
        if err:
            return "failed", None, err
        return "succeeded", output, ""

    async def _worker_loop(self) -> None:
        loop = asyncio.get_running_loop()
        current_task = asyncio.current_task()
        try:
            while not self._closing:
                with self._state_lock:
                    intent_gen = self._intent_generation
                    run_all = self._run_all_sequences
                    req_seqs = tuple(sorted(self._requested_sequences))
                if not run_all and not req_seqs:
                    break
                job = await self._run_db(
                    claim_next_queued_job,
                    sequences=None if run_all else req_seqs,
                    db_path=self._db_path,
                )
                if job is None:
                    with self._state_lock:
                        if self._intent_generation != intent_gen and not self._closing:
                            continue
                        self._active_job_id = None
                        self._active_job_sequence = None
                        self._active_cancel_event = None
                        if self._worker_task is current_task:
                            self._worker_task = None
                            self._run_all_sequences = False
                            self._requested_sequences.clear()
                    break
                job_id = job["id"]
                job_seq = str(job.get("sequence") or "").strip() or None
                cancel_event = threading.Event()
                with self._state_lock:
                    self._active_job_id = job_id
                    self._active_job_sequence = job_seq
                    self._active_cancel_event = cancel_event
                    if self._closing:
                        cancel_event.set()

                try:
                    if not cancel_event.is_set():
                        if await self._run_db(_is_job_cancel_requested, job_id, db_path=self._db_path):
                            cancel_event.set()
                    if cancel_event.is_set():
                        final_state, output, error = "cancelled", None, ""
                    else:
                        public_running = {k: v for k, v in job.items() if k != "request"}
                        self._emit_updated(public_running)
                        final_state, output, error = await loop.run_in_executor(
                            self._executor,
                            functools.partial(self._execute_one_job_sync, job, cancel_event),
                        )
                except asyncio.CancelledError:
                    cancel_event.set()
                    if not self._closing:
                        try:
                            completed = await self._run_db(
                                complete_job,
                                job_id,
                                state="cancelled",
                                output=None,
                                error="",
                                db_path=self._db_path,
                            )
                            self._emit_updated(completed)
                        except Exception:
                            logger.debug("delivery_queue: failed to mark cancelled job", exc_info=True)
                    raise
                except Exception as exc:
                    final_state, output, error = "failed", None, str(exc)
                finally:
                    with self._state_lock:
                        if self._active_job_id == job_id:
                            self._active_job_id = None
                            self._active_job_sequence = None
                            self._active_cancel_event = None

                if self._closing:
                    # Preserve server-restart recovery semantics: unless the user explicitly
                    # requested cancellation, leave the interrupted row in 'running' so the next
                    # server startup's recover_interrupted_jobs() marks it failed with
                    # INTERRUPTED_ON_RESTART_MESSAGE consistently regardless of shutdown timing.
                    user_cancelled = False
                    try:
                        user_cancelled = await self._run_db(
                            _is_job_cancel_requested,
                            job_id,
                            db_path=self._db_path,
                        )
                    except Exception:
                        logger.debug("delivery_queue: failed to inspect cancel_requested on shutdown", exc_info=True)
                    if user_cancelled:
                        completed = await self._run_db(
                            complete_job,
                            job_id,
                            state="cancelled",
                            output=None,
                            error="",
                            db_path=self._db_path,
                        )
                        self._emit_updated(completed)
                    break

                if cancel_event.is_set() and final_state != "cancelled":
                    final_state = "cancelled"
                    output = None
                    error = ""

                completed = await self._run_db(
                    complete_job,
                    job_id,
                    state=final_state,
                    output=output,
                    error=error,
                    db_path=self._db_path,
                )
                self._emit_updated(completed)
        finally:
            with self._state_lock:
                self._active_job_id = None
                self._active_job_sequence = None
                self._active_cancel_event = None
                if self._worker_task is current_task:
                    self._worker_task = None
                    self._run_all_sequences = False
                    self._requested_sequences.clear()
            self._emit_updated()


_RUNNER_LOCK = threading.Lock()
_RUNNER: DeliveryQueueRunner | None = None


def get_runner(server: Any = None) -> DeliveryQueueRunner:
    global _RUNNER
    with _RUNNER_LOCK:
        if _RUNNER is None:
            _RUNNER = DeliveryQueueRunner(server=server)
        elif server is not None:
            _RUNNER.attach_server(server)
        return _RUNNER


def _reset_runner_for_tests() -> None:
    global _RUNNER
    with _RUNNER_LOCK:
        _RUNNER = None
