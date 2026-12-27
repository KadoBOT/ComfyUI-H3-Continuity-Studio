"""Batch DB persistence, state queries, and summary helpers."""

from typing import Any
from ..nodes_core import locks as continuity
import json
import logging
import math
import os
from .. import timeline as rules
import secrets
from .. import store
from .. import studio_db
import time
import uuid

logger = logging.getLogger(__name__)


ACTIVE_STATES = frozenset({"queued", "running", "paused"})


RUNNING_STATES = frozenset({"queued", "running"})


TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})


VALID_STATES = ACTIVE_STATES | TERMINAL_STATES


VALID_MODES = frozenset({"steps", "unrendered"})


MAX_TERMINAL_PER_SEQUENCE = 20


MAX_RETAINED_KEYED = 100


SERVER_BATCH_CLIENT_ID = "h3c-server-batch"


_MERGE_MAX_RETRIES = 2


class BatchError(ValueError):
    """Structured error raised by server batch storage, validation, and step preparation."""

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


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _js_round(value: float) -> int:
    # Match JavaScript Math.round() (.5 rounds toward +Infinity).
    return math.floor(value + 0.5)


def _normalize_request_key(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _default_next_seed() -> int:
    return secrets.randbelow(rules.MAX_SEED + 1)


def _current_step_info(state: Any, steps: list[Any], current_index: int) -> dict[str, Any] | None:
    if state not in ACTIVE_STATES:
        return None
    if not (0 <= current_index < len(steps)) or not isinstance(steps[current_index], dict):
        return None
    step = steps[current_index]
    raw_kind = step.get("resolved_kind") or step.get("kind")
    return {
        "kind": str(raw_kind) if raw_kind is not None else "",
        "id": step.get("id"),
        "number": step.get("number"),
        "box_id": step.get("box_id"),
        "box_number": step.get("box_number"),
        "label": str(step.get("label") or ""),
    }


def public_summary(row: dict[str, Any], *, include_steps: bool = False) -> dict[str, Any]:
    """Build a public batch summary dict; never includes graph_json or base_timeline_json."""
    steps = _decode_json(row.get("steps_json"), [])
    if not isinstance(steps, list):
        steps = []
    current_index = int(row.get("current_index") or 0)
    current_label = ""
    if 0 <= current_index < len(steps) and isinstance(steps[current_index], dict):
        current_label = str(steps[current_index].get("label") or "")
    current_step = _current_step_info(row.get("state"), steps, current_index)

    error_raw = row.get("error_json")
    error = _decode_json(error_raw, None) if error_raw is not None else None

    summary: dict[str, Any] = {
        "id": row["id"],
        "sequence": row["sequence"],
        "project_id": row.get("project_id") or "",
        "title": row.get("title") or "",
        "state": row["state"],
        "mode": row["mode"],
        "timeline_node": row["timeline_node"],
        "context_frames": int(row["context_frames"]) if row.get("context_frames") is not None else 39,
        "total_steps": int(row.get("total_steps") or 0),
        "current_index": current_index,
        "completed_steps": int(row.get("completed_steps") or 0),
        "current_prompt_id": row.get("current_prompt_id"),
        "current_label": current_label,
        "current_step": current_step,
        "pause_requested": bool(row.get("pause_requested")),
        "cancel_requested": bool(row.get("cancel_requested")),
        "pause_reason": row.get("pause_reason") or "",
        "request_key": _normalize_request_key(row.get("request_key")),
        "error": error,
        "created": float(row["created"]),
        "updated": float(row["updated"]),
        "finished": float(row["finished"]) if row.get("finished") is not None else None,
    }
    if include_steps:
        summary["steps"] = steps
    return summary


def find_by_request_key(request_key: str) -> dict[str, Any] | None:
    """Return the raw studio_batches row dict matching `request_key`, or None."""
    key = _normalize_request_key(request_key)
    if key is None:
        return None
    with studio_db.connect() as db:
        row = db.execute(
            "SELECT * FROM studio_batches WHERE request_key = ?",
            (key,),
        ).fetchone()
        return dict(row) if row is not None else None


def _prune_terminal_rows_in_tx(db, sequence: str) -> int:
    keyed_rows = db.execute(
        """
        SELECT id FROM studio_batches
        WHERE request_key IS NOT NULL AND request_key != ''
        ORDER BY COALESCE(finished, updated, created) DESC, created DESC, rowid DESC
        LIMIT ?
        """,
        (MAX_RETAINED_KEYED,),
    ).fetchall()
    protected_keyed = {row["id"] for row in keyed_rows}

    terminal_rows = db.execute(
        """
        SELECT id, request_key FROM studio_batches
        WHERE sequence = ? AND state IN ('succeeded', 'failed', 'cancelled')
        ORDER BY COALESCE(finished, updated, created) DESC, created DESC, rowid DESC
        """,
        (sequence,),
    ).fetchall()

    to_delete: list[str] = []
    unkeyed_seen = 0
    for row in terminal_rows:
        row_id = row["id"]
        is_keyed = bool(_normalize_request_key(row["request_key"]))
        if is_keyed:
            if row_id not in protected_keyed:
                to_delete.append(row_id)
        else:
            unkeyed_seen += 1
            if unkeyed_seen > MAX_TERMINAL_PER_SEQUENCE:
                to_delete.append(row_id)

    if to_delete:
        placeholders = ",".join("?" for _ in to_delete)
        db.execute(f"DELETE FROM studio_batches WHERE id IN ({placeholders})", to_delete)
    return len(to_delete)


def _encode_field(record: dict[str, Any], json_key: str, obj_key: str, default_json: str) -> str:
    if json_key in record:
        val = record[json_key]
        if val is None:
            return default_json
        return val if isinstance(val, str) else _encode_json(val)
    if obj_key in record:
        val = record[obj_key]
        if val is None:
            return default_json
        return val if isinstance(val, str) else _encode_json(val)
    return default_json


def insert_batch(record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Insert a new batch atomically, enforcing request_key idempotency and per-sequence uniqueness.

    Returns `(public_summary, created_new)`.
    """
    sequence = record.get("sequence")
    if not isinstance(sequence, str) or not sequence.strip():
        raise BatchError("invalid_batch", "Batch sequence is required.", status=400)
    sequence = sequence.strip()

    state = str(record.get("state") or "queued")
    if state not in VALID_STATES:
        raise BatchError("invalid_batch", f"Invalid batch state: {state!r}.", status=400)

    mode = str(record.get("mode") or "")
    if mode not in VALID_MODES:
        raise BatchError("invalid_batch", f"Invalid batch mode: {mode!r}.", status=400)

    timeline_node = str(record.get("timeline_node") or "").strip()
    if not timeline_node:
        raise BatchError("invalid_batch", "Batch timeline_node is required.", status=400)

    request_key = _normalize_request_key(record.get("request_key"))
    request_digest = record.get("request_digest")
    if request_digest is not None:
        request_digest = str(request_digest)

    steps_json = _encode_field(record, "steps_json", "steps", "[]")
    parsed_steps = _decode_json(steps_json, [])
    if not isinstance(parsed_steps, list):
        raise BatchError("invalid_batch", "Batch steps must be a list.", status=400)

    total_steps = record.get("total_steps")
    if total_steps is None:
        total_steps = len(parsed_steps)
    total_steps = int(total_steps)

    graph_json = _encode_field(record, "graph_json", "graph", "{}")
    base_timeline_json = _encode_field(record, "base_timeline_json", "base_timeline", "{}")
    error_json = None
    if record.get("error_json") is not None:
        error_json = record["error_json"] if isinstance(record["error_json"], str) else _encode_json(record["error_json"])
    elif record.get("error") is not None:
        error_json = _encode_json(record["error"])

    now = time.time()
    created = float(record["created"]) if record.get("created") is not None else now
    updated = float(record["updated"]) if record.get("updated") is not None else created
    finished = float(record["finished"]) if record.get("finished") is not None else (now if state in TERMINAL_STATES else None)
    batch_id = str(record.get("id") or uuid.uuid4().hex[:16])

    with studio_db.transaction() as db:
        if request_key is not None:
            existing_key = db.execute(
                "SELECT * FROM studio_batches WHERE request_key = ?",
                (request_key,),
            ).fetchone()
            if existing_key is not None:
                if existing_key["request_digest"] == request_digest:
                    return public_summary(dict(existing_key), include_steps=True), False
                raise BatchError(
                    "idempotency_conflict",
                    f"Request key {request_key!r} was already used with a different batch payload.",
                    status=409,
                )

        if state in ACTIVE_STATES:
            existing_active = db.execute(
                """
                SELECT * FROM studio_batches
                WHERE sequence = ? AND state IN ('queued', 'running', 'paused')
                LIMIT 1
                """,
                (sequence,),
            ).fetchone()
            if existing_active is not None:
                active_summary = public_summary(dict(existing_active), include_steps=True)
                raise BatchError(
                    "sequence_batch_active",
                    f"Sequence {sequence!r} already has an active batch ({existing_active['id']}).",
                    status=409,
                    details={"batch": active_summary},
                )

        db.execute(
            """
            INSERT INTO studio_batches (
                id, sequence, project_id, title, state, mode, timeline_node, context_frames,
                total_steps, current_index, completed_steps, current_prompt_id,
                pause_requested, cancel_requested, pause_reason,
                request_key, request_digest, error_json,
                steps_json, graph_json, base_timeline_json,
                created, updated, finished
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                sequence,
                str(record.get("project_id") or ""),
                str(record.get("title") or ""),
                state,
                mode,
                timeline_node,
                int(record.get("context_frames") if record.get("context_frames") is not None else 39),
                total_steps,
                int(record.get("current_index") or 0),
                int(record.get("completed_steps") or 0),
                record.get("current_prompt_id"),
                1 if record.get("pause_requested") else 0,
                1 if record.get("cancel_requested") else 0,
                str(record.get("pause_reason") or ""),
                request_key,
                request_digest,
                error_json,
                steps_json,
                graph_json,
                base_timeline_json,
                created,
                updated,
                finished,
            ),
        )
        row = db.execute("SELECT * FROM studio_batches WHERE id = ?", (batch_id,)).fetchone()
        return public_summary(dict(row), include_steps=True), True


def get_batch(batch_id: str, *, include_graph: bool = False) -> dict[str, Any] | None:
    """Fetch a batch summary by ID. Includes raw graph_json/base_timeline_json only if include_graph=True."""
    if not isinstance(batch_id, str) or not batch_id:
        return None
    with studio_db.connect() as db:
        row = db.execute("SELECT * FROM studio_batches WHERE id = ?", (batch_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    summary = public_summary(data, include_steps=True)
    if include_graph:
        summary["graph_json"] = data["graph_json"]
        summary["base_timeline_json"] = data["base_timeline_json"]
        summary["request_digest"] = data["request_digest"]
    return summary


def list_batches(
    *,
    sequence: str | None = None,
    include_finished: bool = False,
) -> list[dict[str, Any]]:
    """List public batch summaries (never includes graph_json or base_timeline_json)."""
    clauses: list[str] = []
    params: list[Any] = []
    if sequence is not None and sequence != "":
        clauses.append("sequence = ?")
        params.append(sequence)
    if not include_finished:
        clauses.append("state IN ('queued', 'running', 'paused')")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"SELECT * FROM studio_batches {where} "
        "ORDER BY CASE WHEN state IN ('queued', 'running', 'paused') THEN 0 ELSE 1 END ASC, "
        "CASE WHEN state IN ('queued', 'running', 'paused') THEN created END ASC, "
        "updated DESC, rowid DESC"
    )
    with studio_db.connect() as db:
        rows = db.execute(sql, params).fetchall()
    return [public_summary(dict(row), include_steps=False) for row in rows]


def update_batch(
    batch_id: str,
    updates: dict[str, Any],
    *,
    prune_terminal: bool = False,
) -> dict[str, Any]:
    """Apply allowed column updates to a batch and optionally prune terminal payloads & old rows."""
    now = time.time()
    with studio_db.transaction() as db:
        row = db.execute("SELECT * FROM studio_batches WHERE id = ?", (batch_id,)).fetchone()
        if row is None:
            raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
        existing = dict(row)

        fields: dict[str, Any] = {}
        for col in (
            "title",
            "project_id",
            "pause_reason",
            "current_prompt_id",
        ):
            if col in updates:
                val = updates[col]
                fields[col] = None if (col == "current_prompt_id" and val is None) else str(val or "")

        for col in ("context_frames", "total_steps", "current_index", "completed_steps"):
            if col in updates:
                fields[col] = int(updates[col])

        for col in ("pause_requested", "cancel_requested"):
            if col in updates:
                fields[col] = 1 if updates[col] else 0

        if "state" in updates:
            new_state = str(updates["state"])
            if new_state not in VALID_STATES:
                raise BatchError("invalid_batch", f"Invalid batch state: {new_state!r}.", status=400)
            fields["state"] = new_state
        else:
            new_state = existing["state"]

        if "error_json" in updates:
            val = updates["error_json"]
            fields["error_json"] = None if val is None else (val if isinstance(val, str) else _encode_json(val))
        elif "error" in updates:
            val = updates["error"]
            fields["error_json"] = None if val is None else _encode_json(val)

        if "steps_json" in updates:
            val = updates["steps_json"]
            fields["steps_json"] = val if isinstance(val, str) else _encode_json(val)
        elif "steps" in updates:
            fields["steps_json"] = _encode_json(updates["steps"])

        if "graph_json" in updates:
            val = updates["graph_json"]
            fields["graph_json"] = val if isinstance(val, str) else _encode_json(val)
        elif "graph" in updates:
            fields["graph_json"] = _encode_json(updates["graph"])

        if "base_timeline_json" in updates:
            val = updates["base_timeline_json"]
            fields["base_timeline_json"] = val if isinstance(val, str) else _encode_json(val)
        elif "base_timeline" in updates:
            val = updates["base_timeline"]
            fields["base_timeline_json"] = val if isinstance(val, str) else _encode_json(val)

        fields["updated"] = float(updates["updated"]) if "updated" in updates else now

        if new_state in TERMINAL_STATES:
            if "finished" in updates:
                fields["finished"] = float(updates["finished"]) if updates["finished"] is not None else now
            elif existing.get("finished") is None:
                fields["finished"] = now
            if prune_terminal:
                fields["graph_json"] = "{}"
                fields["base_timeline_json"] = "{}"
        elif "finished" in updates:
            fields["finished"] = float(updates["finished"]) if updates["finished"] is not None else None

        set_sql = ", ".join(f"{col} = ?" for col in fields)
        db.execute(
            f"UPDATE studio_batches SET {set_sql} WHERE id = ?",
            [*fields.values(), batch_id],
        )

        if prune_terminal and new_state in TERMINAL_STATES:
            _prune_terminal_rows_in_tx(db, existing["sequence"])

        updated_row = db.execute("SELECT * FROM studio_batches WHERE id = ?", (batch_id,)).fetchone()
        return public_summary(dict(updated_row), include_steps=True)


def has_active_batch(sequence_or_folder: str) -> bool:
    """Return True iff a `queued` or `running` batch targets `sequence_or_folder` (False for `paused`)."""
    if not isinstance(sequence_or_folder, str) or not sequence_or_folder.strip():
        return False
    with studio_db.connect() as db:
        rows = db.execute(
            "SELECT DISTINCT sequence FROM studio_batches WHERE state IN ('queued', 'running')"
        ).fetchall()
    if not rows:
        return False

    is_path = os.sep in sequence_or_folder or (bool(os.altsep) and os.altsep in sequence_or_folder)
    target = os.path.normcase(os.path.normpath(sequence_or_folder))
    seq_root = continuity.sequences_root() if is_path else None

    for row in rows:
        seq = row["sequence"]
        if not is_path:
            if os.path.normcase(seq) == target:
                return True
        else:
            try:
                seq_dir = os.path.normcase(os.path.normpath(store.sequence_dir(seq_root, seq)))
            except ValueError:
                continue
            if seq_dir == target:
                return True
    return False


def cancel_paused_for_sequence(sequence: str) -> list[str]:
    """Cancel any `paused` batches for `sequence`, prune payloads, and return cancelled batch IDs."""
    if not isinstance(sequence, str) or not sequence.strip():
        return []
    now = time.time()
    error_json = _encode_json(
        {"code": "project_deleted", "message": "Cancelled because the project was deleted."}
    )
    with studio_db.transaction() as db:
        rows = db.execute(
            "SELECT id FROM studio_batches WHERE sequence = ? AND state = 'paused'",
            (sequence,),
        ).fetchall()
        if not rows:
            return []
        ids = [row["id"] for row in rows]
        placeholders = ",".join("?" for _ in ids)
        db.execute(
            f"""
            UPDATE studio_batches
            SET state = 'cancelled',
                current_prompt_id = NULL,
                pause_requested = 0,
                cancel_requested = 0,
                pause_reason = '',
                error_json = ?,
                graph_json = '{{}}',
                base_timeline_json = '{{}}',
                updated = ?,
                finished = ?
            WHERE id IN ({placeholders})
            """,
            [error_json, now, now, *ids],
        )
        _prune_terminal_rows_in_tx(db, sequence)
        return ids


from .. import takes_index as _takes_index  # noqa: E402
_takes_index.register_batch_busy_check(has_active_batch)

