"""SQLite persistence, lazy step preparation, and targeted write-back for server-side Studio batches."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import math
import os
import secrets
import sys
import threading
import time
import uuid
from typing import Any, Callable

from . import batch_plan, interrupt, nodes as continuity
from . import patches, project_store, store, story_vram, studio_db, timeline as rules, tracks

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
        return os.path.normcase(seq) == target_norm
    if not seq_root:
        return False
    try:
        seq_dir = store.sequence_dir(seq_root, seq)
    except ValueError:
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
    target_norm = os.path.normcase(os.path.normpath(sequence_or_folder))
    target_real = None
    seq_root = None
    if is_path:
        seq_root = continuity.sequences_root()
        try:
            target_real = os.path.normcase(os.path.realpath(sequence_or_folder))
        except OSError:
            target_real = None

    for row in rows:
        if _matches_sequence_target(
            row["sequence"],
            is_path=is_path,
            target_norm=target_norm,
            target_real=target_real,
            seq_root=seq_root,
        ):
            return True
    return False


def has_active_draft_build(sequence_or_folder: str, *, runner: "StudioBatchRunner | None" = None) -> bool:
    """Thread-safely return True iff the active StudioBatchRunner has any unfinished draft build task for the target."""
    if not isinstance(sequence_or_folder, str) or not sequence_or_folder.strip():
        return False
    active = runner if runner is not None else _active_runner()
    if active is None:
        return False
    return active.has_active_draft_tasks(sequence_or_folder)


def cancel_paused_for_sequence_in_tx(db, sequence: str) -> tuple[list[str], list[dict[str, Any]]]:
    """Cancel any `paused` batches for `sequence` inside an existing `studio_db` transaction.

    Returns `(cancelled_ids, summaries)` so the caller can emit WebSocket updates after commit.
    """
    if not isinstance(sequence, str) or not sequence.strip():
        return [], []
    now = time.time()
    error_json = _encode_json(
        {"code": "project_deleted", "message": "Cancelled because the project was deleted."}
    )
    rows = db.execute(
        "SELECT id FROM studio_batches WHERE sequence = ? AND state = 'paused'",
        (sequence,),
    ).fetchall()
    if not rows:
        return [], []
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
    updated_rows = db.execute(
        f"SELECT * FROM studio_batches WHERE id IN ({placeholders})",
        ids,
    ).fetchall()
    summaries = [public_summary(dict(row), include_steps=True) for row in updated_rows]
    _prune_terminal_rows_in_tx(db, sequence)
    return ids, summaries


def emit_batch_updates(summaries: list[dict[str, Any]], *, step_completed: bool = False) -> None:
    """Best-effort broadcast of `h3c-batch-updated` WebSocket events via the active runner."""
    if not summaries:
        return
    runner = _active_runner()
    if runner is None:
        return
    for summary in summaries:
        try:
            runner._emit_updated(summary, step_completed=step_completed)
        except Exception:
            logger.debug("studio_batches: failed to emit batch update", exc_info=True)


def cancel_paused_for_sequence(sequence: str) -> list[str]:
    """Cancel any `paused` batches for `sequence`, prune payloads, notify clients, and return cancelled batch IDs."""
    if not isinstance(sequence, str) or not sequence.strip():
        return []
    with studio_db.transaction() as db:
        ids, summaries = cancel_paused_for_sequence_in_tx(db, sequence)
    emit_batch_updates(summaries, step_completed=False)
    return ids


# ---------------------------------------------------------------------------
# Lazy step preparation (mirrors h3c_timeline_editor.mjs + h3c_timeline_model.mjs)
# ---------------------------------------------------------------------------

def _tracks_enabled(state: dict[str, Any]) -> bool:
    return isinstance(state.get("tracks"), list)


def _is_batch_eligible(box: Any) -> bool:
    if not isinstance(box, dict) or box.get("imported") is True:
        return False
    source_take = box.get("source_take")
    if isinstance(source_take, str) and source_take.strip():
        return False
    if not isinstance(source_take, str) and source_take:
        return False
    if box.get("freeze"):
        return False
    return True


def _max_frames(state: dict[str, Any]) -> int:
    mf = state.get("max_frames")
    return mf if _is_int(mf) else rules.MAX_FRAMES


def _visible_length_raw(box: dict[str, Any]) -> int:
    freeze = box.get("freeze")
    is_freeze = isinstance(freeze, dict) and _is_int(freeze.get("frames"))
    if is_freeze:
        rendered = freeze["frames"]
    else:
        raw_frames = box.get("frames")
        rendered = int(raw_frames) if _is_finite_number(raw_frames) else 0
    trim_in = box.get("trim_in")
    t_in = trim_in if _is_int(trim_in) and trim_in > 0 else 0
    trim_out = box.get("trim_out")
    t_out = min(rendered, trim_out) if _is_int(trim_out) else rendered
    trimmed = max(0, t_out - t_in)
    if is_freeze or trimmed <= 0:
        return trimmed
    speed = box.get("speed")
    if _is_finite_number(speed) and rules.MIN_CLIP_SPEED <= float(speed) <= rules.MAX_CLIP_SPEED:
        spd = float(speed)
        if abs(spd - rules.DEFAULT_CLIP_SPEED) > 1e-6:
            return rules.retimed_frames(trimmed, spd)
    return trimmed


def _tracks_previous_index(state: dict[str, Any], index: int, *, adjacent: bool = True) -> int | None:
    boxes = state["boxes"]
    if not _tracks_enabled(state):
        return index - 1 if index > 0 else None
    box = boxes[index]
    track = box.get("track")
    target_start = box.get("start")
    before = -1
    best_start = -math.inf
    for i, other in enumerate(boxes):
        if other.get("track") != track:
            continue
        s = other.get("start")
        if s < target_start or (s == target_start and i < index):
            if s > best_start or (s == best_start and i > before):
                before = i
                best_start = s
    if before < 0:
        return None
    if not adjacent:
        return before
    return before if boxes[before].get("start") + _visible_length_raw(boxes[before]) == target_start else None


def _tracks_following_index(state: dict[str, Any], index: int) -> int | None:
    boxes = state["boxes"]
    if not _tracks_enabled(state):
        return index + 1 if index + 1 < len(boxes) else None
    box = boxes[index]
    track = box.get("track")
    target_start = box.get("start")
    after = -1
    best_start = math.inf
    for i, other in enumerate(boxes):
        if other.get("track") != track:
            continue
        s = other.get("start")
        if s > target_start or (s == target_start and i > index):
            if s < best_start or (s == best_start and i < after):
                after = i
                best_start = s
    if after < 0:
        return None
    return after if target_start + _visible_length_raw(box) == boxes[after].get("start") else None


def _is_fresh(state: dict[str, Any], index: int) -> bool:
    box = state["boxes"][index]
    if box.get("cut"):
        return True
    if _tracks_enabled(state):
        return _tracks_previous_index(state, index, adjacent=False) is None
    return index == 0


def _played_frames_value(frames: Any, exact: bool, fresh: bool) -> int:
    if exact:
        return max(1, _js_round(float(frames)) if _is_finite_number(frames) else 0)
    offset = 5 if fresh else 0
    val = float(frames) if _is_finite_number(frames) else math.nan
    steps = max(1, _js_round((val - offset) / rules.GRID)) if math.isfinite(val) else 1
    return rules.GRID * steps + offset


def _rendered_frames(state: dict[str, Any], index: int) -> int:
    box = state["boxes"][index]
    freeze = box.get("freeze")
    if isinstance(freeze, dict) and _is_int(freeze.get("frames")) and freeze["frames"] > 0:
        return freeze["frames"]
    if not _is_finite_number(box.get("frames")):
        return 0
    return _played_frames_value(
        box["frames"],
        bool(box.get("exact")) or box.get("imported") is True,
        _is_fresh(state, index),
    )


def _fit_exact(frames: Any, fresh: bool, context: int, limit: int) -> int:
    _, high = rules.frame_limits(fresh, context, limit)
    n = _js_round(float(frames)) if _is_finite_number(frames) else 0
    return min(max(1, n), high)


def _snap_frames_within(frames: Any, fresh: bool, context: int, limit: int) -> int:
    offset = 5 if fresh else 0
    _, high = rules.frame_limits(fresh, context, limit)
    val = float(frames) if _is_finite_number(frames) else 192.0
    most_steps = (high - offset) // rules.GRID
    snapped = rules.snap_frames(_js_round(val), fresh)
    if most_steps >= 1:
        max_snapped = rules.GRID * most_steps + offset
        if snapped > max_snapped:
            snapped = max_snapped
    return snapped


def _has_renderable_clip_edits(state: dict[str, Any], index: int) -> bool:
    box = state["boxes"][index]
    if box.get("imported") is True:
        return True
    if box.get("freeze"):
        return True
    source_take = box.get("source_take")
    if isinstance(source_take, str) and source_take.strip():
        return True
    audio_source_take = box.get("audio_source_take")
    if isinstance(audio_source_take, str) and audio_source_take.strip():
        return True
    speed = box.get("speed")
    if _is_finite_number(speed) and abs(float(speed) - rules.DEFAULT_CLIP_SPEED) > 1e-6:
        return True
    if box.get("reverse") is True:
        return True
    if box.get("audio_pitch_preserve") is False:
        return True
    rendered = _rendered_frames(state, index)
    trim_in = box.get("trim_in")
    trim_out = box.get("trim_out")
    has_trim_in = _is_int(trim_in) and trim_in > 0
    has_trim_out = _is_int(trim_out) and trim_out < rendered
    return has_trim_in or has_trim_out


def _rebase_after_length_change(box: dict[str, Any], t_in: int, new_frames: int, fresh: bool) -> None:
    max_local = max(0, new_frames - (1 if fresh else 0))

    if isinstance(box.get("patches"), list):
        kept_patches = []
        for raw in box["patches"]:
            if not isinstance(raw, dict) or raw.get("kind") == "take":
                continue
            in_f = max(0, raw["in_frame"] - t_in)
            out_f = min(new_frames, raw["out_frame"] - t_in)
            if in_f >= out_f:
                continue
            copied = {**raw, "in_frame": in_f, "out_frame": out_f, "snapped_start": None, "snapped_end": None}
            if isinstance(copied.get("keyframe_guides"), list):
                kept_guides = []
                for entry in copied["keyframe_guides"]:
                    if not isinstance(entry, dict) or not _is_int(entry.get("frame")):
                        continue
                    gf = entry["frame"] - t_in
                    if in_f <= gf < out_f:
                        kept_guides.append({**entry, "frame": gf})
                kept_guides.sort(key=lambda g: g["frame"])
                copied["keyframe_guides"] = kept_guides
                if kept_guides:
                    copied["guide_frame"] = kept_guides[0]["frame"]
                    copied["keyframe_image"] = copy.deepcopy(kept_guides[0].get("image"))
                else:
                    copied.pop("guide_frame", None)
                    copied["keyframe_image"] = None
            elif copied.get("guide_frame") is not None:
                gf = copied["guide_frame"] - t_in
                if in_f <= gf < out_f:
                    copied["guide_frame"] = gf
                else:
                    copied.pop("guide_frame", None)
            if isinstance(copied.get("spatial_mask"), dict):
                patches.rebase_spatial_mask_keyframes(copied, in_f + t_in, out_f + t_in, t_in)
            kept_patches.append(copied)
        if kept_patches:
            box["patches"] = kept_patches
        else:
            box.pop("patches", None)

    if isinstance(box.get("previews"), list):
        kept_previews = []
        for item in box["previews"]:
            if isinstance(item, dict) and _is_finite_number(item.get("frame")):
                next_frame = item["frame"] - t_in
                if next_frame < 0 or next_frame > max_local:
                    continue
                kept_previews.append({**item, "frame": next_frame})
            else:
                kept_previews.append(item)
        if kept_previews:
            box["previews"] = kept_previews
        else:
            box.pop("previews", None)

    if isinstance(box.get("plate_changes"), list):
        at_zero: dict[Any, dict[str, Any]] = {}
        later: list[dict[str, Any]] = []
        for change in sorted(box["plate_changes"], key=lambda item: item["frame"]):
            next_frame = change["frame"] - t_in
            if next_frame <= 0:
                at_zero[change["slot"]] = {**change, "frame": 0}
            elif next_frame <= max_local:
                later.append({**change, "frame": next_frame})
        kept_changes = sorted([*at_zero.values(), *later], key=lambda item: item["frame"])
        if kept_changes:
            box["plate_changes"] = kept_changes
        else:
            box.pop("plate_changes", None)

    switch = box.get("switch")
    if isinstance(switch, dict) and isinstance(switch.get("cuts"), list):
        switch["cuts"] = [
            {**cut, "at": cut["at"] - t_in}
            for cut in switch["cuts"]
            if 0 < cut["at"] - t_in < new_frames
        ]


def _commit_clip_edits_for_render(state: dict[str, Any], index: int, context: int) -> bool:
    if not _has_renderable_clip_edits(state, index):
        return False
    box = state["boxes"][index]
    rendered = _rendered_frames(state, index)
    trim_in = box.get("trim_in")
    trim_out = box.get("trim_out")
    t_in = trim_in if _is_int(trim_in) and trim_in > 0 else 0
    t_out = min(rendered, trim_out) if _is_int(trim_out) else rendered
    trimmed = max(1, t_out - t_in)
    is_freeze = bool(box.get("freeze"))
    raw_speed = box.get("speed")
    speed = (
        float(raw_speed)
        if (not is_freeze and _is_finite_number(raw_speed) and rules.MIN_CLIP_SPEED <= float(raw_speed) <= rules.MAX_CLIP_SPEED)
        else rules.DEFAULT_CLIP_SPEED
    )
    is_retimed = (not is_freeze) and (
        abs(speed - rules.DEFAULT_CLIP_SPEED) > 1e-6
        or box.get("reverse") is True
        or box.get("audio_pitch_preserve") is False
    )
    visible = max(1, trimmed if is_freeze else rules.retimed_frames(trimmed, speed))
    fresh = _is_fresh(state, index)
    most = _max_frames(state)
    was_imported = box.get("imported") is True
    was_trimmed = t_in > 0 or t_out < rendered or is_freeze or is_retimed
    following = _tracks_following_index(state, index)
    has_continuing_follower = following is not None and not _is_fresh(state, following)

    next_frames = _fit_exact(visible, fresh, context, most)
    if has_continuing_follower and next_frames != _played_frames_value(next_frames, False, fresh):
        snapped = _snap_frames_within(next_frames, fresh, context, most)
        low, _ = rules.frame_limits(fresh, context, most)
        if _tracks_enabled(state):
            next_box = state["boxes"][following]
            while box["start"] + snapped > next_box["start"] and snapped - rules.GRID >= low:
                snapped -= rules.GRID
        next_frames = snapped
        box.pop("exact", None)
    elif next_frames != _played_frames_value(next_frames, False, fresh):
        box["exact"] = True
    elif was_trimmed or was_imported:
        box.pop("exact", None)

    box["frames"] = next_frames
    for key in (
        "trim_in",
        "trim_out",
        "source_take",
        "audio_source_take",
        "source_box",
        "freeze",
        "imported",
        "import_name",
        "speed",
        "reverse",
        "audio_pitch_preserve",
    ):
        box.pop(key, None)
    if was_trimmed or next_frames != rendered:
        _rebase_after_length_change(box, t_in, next_frames, fresh)
    if _tracks_enabled(state):
        if next_frames > visible:
            track_id = box.get("track")
            items = [
                (i, item)
                for i, item in enumerate(state.get("boxes") or [])
                if isinstance(item, dict) and item.get("track") == track_id and _is_int(item.get("start")) and item["start"] >= 0
            ]
            items.sort(key=lambda pair: (pair[1]["start"], pair[0]))
            cursor = 0
            for _, item in items:
                if item["start"] < cursor:
                    item["start"] = cursor
                cursor = item["start"] + max(0, _visible_length_raw(item))
        if next_frames != visible:
            tracks.reconcile_overlap_switches(state, duration=lambda item, _i: _visible_length_raw(item))
    return True


def _kept_bridges(state: dict[str, Any]) -> list[dict[str, Any]]:
    boxes = state.get("boxes") or []
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    for bridge in state.get("bridges") or []:
        if not isinstance(bridge, dict):
            continue
        before_id = bridge.get("before")
        idx = next((i for i, box in enumerate(boxes) if isinstance(box, dict) and box.get("id") == before_id), -1)
        prev_idx = (
            None
            if idx < 0
            else (_tracks_previous_index(state, idx, adjacent=True) if _tracks_enabled(state) else (idx - 1 if idx > 0 else None))
        )
        if prev_idx is None or not boxes[idx].get("cut") or before_id in seen:
            continue
        if bridge.get("mode") == "replace" and (boxes[idx].get("layers") or boxes[prev_idx].get("layers")):
            continue
        seen.add(before_id)
        kept.append(bridge)
    return kept


def _roll_distinct_seed(prev: Any, seed_fn: Callable[[], int]) -> int:
    while True:
        candidate = int(seed_fn())
        if candidate != prev:
            return candidate


def prepare_batch_step(
    timeline_doc: dict[str, Any],
    step: dict[str, Any],
    *,
    context_frames: int = 39,
    next_seed: Callable[[], int] | None = None,
    defer_full_video: bool | None = None,
    keep_seeds: bool = False,
) -> dict[str, Any]:
    """Lazily prepare one batch step on a deep copy of `timeline_doc`.

    Mirrors `web/h3c_timeline_editor.mjs:prepareBatchStep` and
    `web/h3c_timeline_model.mjs:commitClipEditsForRender`.
    """
    if not isinstance(step, dict) or not isinstance(timeline_doc, dict) or not isinstance(timeline_doc.get("boxes"), list):
        raise BatchError("invalid_batch_step", "Batch step is missing.", status=400)

    state = copy.deepcopy(timeline_doc)
    boxes = state["boxes"]
    seed_fn = next_seed if next_seed is not None else _default_next_seed
    effective_defer = bool(step.get("defer_full_video", False)) if defer_full_video is None else bool(defer_full_video)
    keep_seed = bool(keep_seeds or step.get("keep_seed", False))
    kind = step.get("kind")

    if kind == "box":
        step_id = step.get("id")
        idx = next((i for i, item in enumerate(boxes) if isinstance(item, dict) and item.get("id") == step_id), -1)
        if idx < 0:
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('number') or step_id} ({step_id}) was removed before it could be rendered.",
                status=400,
            )
        box = boxes[idx]
        if not _is_batch_eligible(box):
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('number') or idx + 1} ({step_id}) is no longer eligible for batch rendering.",
                status=400,
            )
        before_box = copy.deepcopy(box)
        changed = False
        set_fields: dict[str, Any] = {}
        delete_fields: list[str] = []
        box_starts: dict[str, int] = {}

        if _has_renderable_clip_edits(state, idx):
            before_starts = {
                item["id"]: item["start"]
                for item in boxes
                if isinstance(item, dict) and isinstance(item.get("id"), str) and _is_int(item.get("start"))
            }
            _commit_clip_edits_for_render(state, idx, context_frames)
            changed = True
            set_fields["frames"] = box["frames"]
            if "exact" in box:
                set_fields["exact"] = box["exact"]
            else:
                delete_fields.append("exact")
            for key in (
                "trim_in",
                "trim_out",
                "source_take",
                "audio_source_take",
                "source_box",
                "freeze",
                "imported",
                "import_name",
                "speed",
                "reverse",
                "audio_pitch_preserve",
            ):
                delete_fields.append(key)
            for key in ("patches", "previews", "plate_changes"):
                if key in before_box and box.get(key) != before_box.get(key):
                    if key in box:
                        set_fields[key] = copy.deepcopy(box[key])
                    else:
                        delete_fields.append(key)
            if (
                isinstance(before_box.get("switch"), dict)
                and isinstance(box.get("switch"), dict)
                and box["switch"].get("cuts") != before_box["switch"].get("cuts")
            ):
                set_fields["switch_cuts"] = copy.deepcopy(box["switch"]["cuts"])
            for item in boxes:
                if not isinstance(item, dict):
                    continue
                item_id = item.get("id")
                item_start = item.get("start")
                if (
                    isinstance(item_id, str)
                    and _is_int(item_start)
                    and item_id in before_starts
                    and item_start != before_starts[item_id]
                ):
                    box_starts[item_id] = item_start

        if (not keep_seed and box.get("seed_mode") == "randomize") or box.get("seed") is None:
            box["seed"] = _roll_distinct_seed(box.get("seed"), seed_fn)
            set_fields["seed"] = box["seed"]
            changed = True

        request: dict[str, Any] = {"render_box": idx + 1}
        if step.get("unfreeze_ending"):
            request["unfreeze_ending"] = True
        if effective_defer:
            request["defer_full_video"] = True

        if changed:
            mutation: dict[str, Any] | None = {
                "kind": "box",
                "box_id": box["id"],
                "set": set_fields,
                "delete": delete_fields,
            }
            if box_starts:
                mutation["box_starts"] = box_starts
        else:
            mutation = None
        return {
            "timeline": state,
            "request": request,
            "changed": changed,
            "mutation": mutation,
            "display_label": str(step.get("label") or f"Clip {idx + 1}"),
        }

    if kind == "layer":
        box_id = step.get("box_id")
        layer_id = step.get("id")
        idx = next((i for i, item in enumerate(boxes) if isinstance(item, dict) and item.get("id") == box_id), -1)
        if idx < 0:
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('box_number') or box_id} ({box_id}) was removed before video {step.get('label') or layer_id} could be rendered.",
                status=400,
            )
        box = boxes[idx]
        if not _is_batch_eligible(box):
            raise BatchError(
                "invalid_batch_step",
                f"Clip {step.get('box_number') or idx + 1} ({box_id}) is no longer eligible for batch rendering video {step.get('label') or layer_id}.",
                status=400,
            )
        layer = next((item for item in (box.get("layers") or []) if isinstance(item, dict) and item.get("id") == layer_id), None)
        if layer is None:
            raise BatchError(
                "invalid_batch_step",
                f"Video {step.get('label') or layer_id} ({layer_id}) was removed from Clip {idx + 1} before it could be rendered.",
                status=400,
            )
        seed_mode = layer.get("seed_mode") if layer.get("seed_mode") is not None else (box.get("seed_mode") if box.get("seed_mode") is not None else "fixed")
        changed = False
        mutation = None
        if (not keep_seed and seed_mode == "randomize") or layer.get("seed") is None:
            layer["seed"] = _roll_distinct_seed(layer.get("seed"), seed_fn)
            changed = True
            mutation = {
                "kind": "layer",
                "box_id": box["id"],
                "layer_id": layer["id"],
                "set": {"seed": layer["seed"]},
                "delete": [],
            }

        request = {"render_layer": layer["id"]}
        if effective_defer:
            request["defer_full_video"] = True
        return {
            "timeline": state,
            "request": request,
            "changed": changed,
            "mutation": mutation,
            "display_label": str(step.get("label") or layer.get("label") or f"Clip {idx + 1} · {layer['id']}"),
        }

    if kind == "bridge":
        bridge_id = step.get("id")
        bridge = next(
            (item for item in _kept_bridges(state) if item.get("before") == bridge_id and item.get("bypass") is not True),
            None,
        )
        if bridge is None:
            raise BatchError(
                "invalid_batch_step",
                f"Bridge before Clip {step.get('number') or bridge_id} ({bridge_id}) was removed or bypassed before it could be rendered.",
                status=400,
            )
        request = {"render_bridge": bridge_id}
        if effective_defer:
            request["defer_full_video"] = True
        return {
            "timeline": state,
            "request": request,
            "changed": False,
            "mutation": None,
            "display_label": str(step.get("label") or f"Bridge before Clip {step.get('number') or bridge_id}"),
        }

    raise BatchError("invalid_batch_step", f"Unsupported batch step kind: {kind!r}.", status=400)


# ---------------------------------------------------------------------------
# Concurrent-edit-safe targeted write-back to project_store
# ---------------------------------------------------------------------------

def merge_step_mutation_to_project(project_id: str, sequence: str, mutation: dict[str, Any]) -> bool:
    """Apply a single box/layer step mutation onto the latest saved project timeline.

    Retries up to 2 times on concurrent revision conflicts and never clobbers unrelated clips or fields.
    """
    if not project_id or not isinstance(mutation, dict):
        return False
    set_fields = mutation.get("set") or {}
    delete_fields = mutation.get("delete") or ()
    kind = mutation.get("kind")
    raw_box_starts = mutation.get("box_starts") if kind == "box" else None
    box_starts = raw_box_starts if isinstance(raw_box_starts, dict) else {}
    if not set_fields and not delete_fields and not box_starts:
        return False

    box_id = mutation.get("box_id")
    layer_id = mutation.get("layer_id")

    for attempt in range(_MERGE_MAX_RETRIES + 1):
        latest = project_store.load_current(project_id)
        if latest is None:
            return False
        if (latest.get("sequence") or "") != sequence:
            logger.warning(
                "studio_batches: skipping write-back for %s (project sequence %r != batch sequence %r)",
                project_id,
                latest.get("sequence"),
                sequence,
            )
            return False

        tl = copy.deepcopy(latest.get("timeline") or {})
        boxes = tl.get("boxes")
        if not isinstance(boxes, list):
            logger.warning("studio_batches: skipping write-back for %s (missing boxes list)", project_id)
            return False

        box = next((b for b in boxes if isinstance(b, dict) and b.get("id") == box_id), None)
        if box is None:
            logger.warning("studio_batches: box %r missing during write-back for %s", box_id, project_id)
            return False

        if kind == "box":
            target = box
        elif kind == "layer":
            target = next(
                (l for l in (box.get("layers") or []) if isinstance(l, dict) and l.get("id") == layer_id),
                None,
            )
            if target is None:
                logger.warning(
                    "studio_batches: layer %r on box %r missing during write-back for %s",
                    layer_id,
                    box_id,
                    project_id,
                )
                return False
        else:
            return False

        for key, value in set_fields.items():
            if key == "switch_cuts":
                if isinstance(target.get("switch"), dict):
                    target["switch"]["cuts"] = copy.deepcopy(value)
            else:
                target[key] = copy.deepcopy(value)
        for key in delete_fields:
            target.pop(key, None)

        if kind == "box" and box_starts:
            boxes_by_id = {
                b["id"]: b
                for b in boxes
                if isinstance(b, dict) and isinstance(b.get("id"), str)
            }
            for shifted_id, shifted_start in box_starts.items():
                if not _is_int(shifted_start) or shifted_start < 0:
                    continue
                shifted_box = boxes_by_id.get(shifted_id)
                if shifted_box is None:
                    continue
                current_start = shifted_box.get("start")
                if _is_int(current_start) and current_start >= shifted_start:
                    continue
                shifted_box["start"] = shifted_start

        if kind == "box" and _tracks_enabled(tl):
            tracks.reconcile_overlap_switches(tl, duration=lambda item, _i: _visible_length_raw(item))

        res = project_store.save_current(
            project_id,
            title=None,
            sequence=latest["sequence"],
            timeline=tl,
            story_settings=None,
            expected_revision=latest["revision"],
            client_id=SERVER_BATCH_CLIENT_ID,
            _notify=True,
        )
        if not res.get("conflict"):
            return True
        if attempt < _MERGE_MAX_RETRIES:
            logger.debug(
                "studio_batches: revision conflict merging %s onto %s (attempt %d/%d); retrying",
                kind,
                project_id,
                attempt + 1,
                _MERGE_MAX_RETRIES + 1,
            )

    logger.warning(
        "studio_batches: exhausted retries merging %s onto %s for sequence %r",
        kind,
        project_id,
        sequence,
    )
    return False


# ---------------------------------------------------------------------------
# Per-sequence prompt discovery, scoped cancellation, & StudioBatchRunner
# ---------------------------------------------------------------------------

_SEQUENCE_NODES = ("H3C_Timeline", "H3C_Sequence")
_PRIMITIVE_STRING_NODES = ("PrimitiveString", "PrimitiveStringMultiline")
_TRANSIENT_REQUEST_KEYS = (
    "render_box",
    "render_layer",
    "render_bridge",
    "render_patch",
    "render_flatten",
    "unfreeze_ending",
    "defer_full_video",
    "rebuild_continuity",
    "flatten_box",
)
_MISSING_STRIKE_LIMIT = 2
_SETTING_KEYS = (
    "width",
    "height",
    "context_frames",
    "carry_audio",
    "ref_image_size",
    "audio_context_frames",
    "pin_target_audio",
    "trigger_words",
)


def _resolve_node_sequence_name(node: dict[str, Any], graph: dict[str, Any]) -> str | None:
    name = (node.get("inputs") or {}).get("name")
    if isinstance(name, list):
        if len(name) != 2 or type(name[1]) is not int or name[1] != 0:
            return None
        source = graph.get(str(name[0]))
        if not isinstance(source, dict) or source.get("class_type") not in _PRIMITIVE_STRING_NODES:
            return None
        name = (source.get("inputs") or {}).get("value")
    return name if isinstance(name, str) and name.strip() else None


def _get_queue_snapshot(queue) -> tuple[list[Any], list[Any]]:
    lock = getattr(queue, "mutex", None)
    if lock is not None:
        with lock:
            return queue.get_current_queue_volatile()
    return queue.get_current_queue_volatile()


def _inspect_prompt_unlocked(queue, prompt_id: str) -> tuple[str, dict[str, Any] | None]:
    running, pending = queue.get_current_queue_volatile()
    if any(isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id for row in running):
        return "running", None
    if any(isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id for row in pending):
        return "pending", None
    history = queue.get_history(prompt_id=prompt_id)
    if isinstance(history, dict) and prompt_id in history:
        return "history", history[prompt_id]
    return "missing", None


def active_sequence_prompts(instance, sequence: str, *, exclude_ids=()) -> list[str]:
    """Return prompt_ids running or queued that target `sequence`, excluding `exclude_ids`."""
    if instance is None or not isinstance(sequence, str) or not sequence.strip():
        return []
    queue = getattr(instance, "prompt_queue", None)
    if queue is None:
        return []
    seq_root = continuity.sequences_root()
    try:
        target_dir = os.path.normcase(os.path.normpath(store.sequence_dir(seq_root, sequence)))
    except ValueError:
        return []

    excluded = {pid for pid in (exclude_ids or ()) if isinstance(pid, str) and pid}
    running, pending = _get_queue_snapshot(queue)
    found: list[str] = []
    seen: set[str] = set()
    for row in [*running, *pending]:
        if not isinstance(row, (list, tuple)) or len(row) <= 2:
            continue
        prompt_id, graph = row[1], row[2]
        if not isinstance(prompt_id, str) or not prompt_id or prompt_id in excluded or prompt_id in seen:
            continue
        if not isinstance(graph, dict):
            continue
        for node in graph.values():
            if not isinstance(node, dict) or node.get("class_type") not in _SEQUENCE_NODES:
                continue
            name = _resolve_node_sequence_name(node, graph)
            if name is None:
                continue
            try:
                node_dir = os.path.normcase(os.path.normpath(store.sequence_dir(seq_root, name)))
            except ValueError:
                continue
            if node_dir == target_dir:
                found.append(prompt_id)
                seen.add(prompt_id)
                break
    return found


def cancel_prompt(instance, prompt_id: str) -> bool:
    """Remove `prompt_id` from pending queue and interrupt it ONLY if it is the running prompt."""
    if instance is None or not isinstance(prompt_id, str) or not prompt_id:
        return False
    queue = getattr(instance, "prompt_queue", None)
    if queue is None:
        return False
    removed, interrupted = interrupt.cancel_prompt(queue, prompt_id)
    return removed or interrupted


def _canonical_request_digest(body: dict[str, Any]) -> str:
    payload = {
        "sequence": body.get("sequence"),
        "project_id": body.get("project_id") or "",
        "title": body.get("title") or "",
        "mode": body.get("mode"),
        "timeline_node": body.get("timeline_node"),
        "context_frames": body.get("context_frames", 39),
        "steps": body.get("steps"),
        "prompt": body.get("prompt"),
        "outputs": body.get("outputs"),
        "workflow": body.get("workflow"),
        "base_timeline": body.get("base_timeline"),
    }
    if body.get("keep_seeds"):
        payload["keep_seeds"] = True
    try:
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BatchError("invalid_batch", f"Batch request payload is not valid JSON: {exc}", status=400) from exc
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _format_error_reason(reason: Any) -> str:
    if isinstance(reason, dict):
        message = str(reason.get("message") or "").strip()
        details = str(reason.get("details") or "").strip()
        if message and details:
            return f"{message}: {details}"
        return message or details
    return str(reason or "").strip()


def _extract_validation_error(error: Any, node_errors: Any, *, step_index: int) -> dict[str, Any]:
    node_id = None
    node_type = None
    message = ""
    if isinstance(node_errors, dict):
        for nid, entry in node_errors.items():
            if not isinstance(entry, dict):
                continue
            errors = entry.get("errors") or []
            if not errors:
                continue
            node_id = str(nid)
            raw_type = entry.get("class_type")
            node_type = str(raw_type) if raw_type else None
            message = _format_error_reason(errors[0])
            break
    if not message:
        message = _format_error_reason(error) or "Prompt validation failed."
    result: dict[str, Any] = {
        "code": "validation_failed",
        "message": message,
        "step_index": step_index,
    }
    if node_id is not None:
        result["node_id"] = node_id
    if node_type is not None:
        result["node_type"] = node_type
    return result


def _extract_execution_error(exec_error: Any, status_info: dict[str, Any], *, step_index: int) -> dict[str, Any]:
    node_id = None
    node_type = None
    message = ""
    if isinstance(exec_error, (list, tuple)) and len(exec_error) > 1 and isinstance(exec_error[1], dict):
        info = exec_error[1]
        if info.get("node_id") is not None:
            node_id = str(info["node_id"])
        if info.get("node_type"):
            node_type = str(info["node_type"])
        message = str(info.get("exception_message") or info.get("message") or "").strip()
    if not message:
        message = str(status_info.get("exception_message") or "Execution failed.").strip()
    result: dict[str, Any] = {
        "code": "execution_error",
        "message": message,
        "step_index": step_index,
    }
    if node_id is not None:
        result["node_id"] = node_id
    if node_type is not None:
        result["node_type"] = node_type
    return result


def _resolve_context_frames(prompt: dict[str, Any], timeline_node: str) -> int:
    from . import timeline_prepare

    target_node = prompt.get(timeline_node)
    inputs = target_node.get("inputs") if isinstance(target_node, dict) else None
    raw = inputs.get("context_frames") if isinstance(inputs, dict) else None
    if raw is None or raw == "":
        return 39
    try:
        resolved, _ = timeline_prepare.scalar(raw, prompt, "settings.context_frames")
    except ValueError:
        return 39
    if isinstance(resolved, str) and resolved.strip().isdigit():
        resolved = int(resolved.strip())
    if _is_int(resolved) and resolved >= 0:
        return resolved
    return 39


def _resolve_chain_settings(
    graph_json: Any,
    timeline_node: str,
    *,
    fallback_context_frames: Any = None,
) -> dict[str, Any]:
    """Resolve persisted H3C_Timeline chain settings from graph_json using timeline_prepare.scalar."""
    from . import timeline_prepare

    graph = _decode_json(graph_json, {})
    prompt = graph.get("prompt") if isinstance(graph, dict) else None
    if not isinstance(prompt, dict):
        prompt = {}
    node_entry = prompt.get(str(timeline_node)) if timeline_node else None
    raw_inputs = node_entry.get("inputs") if isinstance(node_entry, dict) else None
    inputs = raw_inputs if isinstance(raw_inputs, dict) else {}

    settings: dict[str, Any] = {}
    for key in _SETTING_KEYS:
        if key not in inputs:
            continue
        raw_val = inputs[key]
        if raw_val is None:
            if key == "audio_context_frames":
                settings["audio_context_frames"] = None
            continue
        try:
            resolved, _ = timeline_prepare.scalar(raw_val, prompt, "settings." + key)
        except (ValueError, TypeError, KeyError, AttributeError):
            if key == "audio_context_frames":
                settings["audio_context_frames"] = None
            continue
        if resolved is None:
            if key == "audio_context_frames":
                settings["audio_context_frames"] = None
            continue
        settings[key] = resolved

    if "audio_context_frames" in settings and settings["audio_context_frames"] is not None:
        acf = settings["audio_context_frames"]
        if isinstance(acf, str):
            acf_s = acf.strip()
            if acf_s.isascii() and acf_s.isdigit():
                acf = int(acf_s)
        if _is_int(acf) and acf >= 0:
            settings["audio_context_frames"] = acf
        else:
            settings["audio_context_frames"] = None

    if "context_frames" in settings:
        ctx = settings["context_frames"]
        if isinstance(ctx, str):
            ctx_s = ctx.strip()
            if ctx_s.isascii() and ctx_s.isdigit():
                ctx = int(ctx_s)
        if _is_int(ctx) and ctx >= 0:
            settings["context_frames"] = ctx
        else:
            settings.pop("context_frames", None)

    if "context_frames" not in settings:
        fallback_ctx = fallback_context_frames
        if isinstance(fallback_ctx, str):
            fallback_s = fallback_ctx.strip()
            if fallback_s.isascii() and fallback_s.isdigit():
                fallback_ctx = int(fallback_s)
        settings["context_frames"] = fallback_ctx if _is_int(fallback_ctx) and fallback_ctx >= 0 else 39

    return settings


def _normalize_create_payload(body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise BatchError("invalid_batch", "Batch request must be a JSON object.", status=400)

    raw_sequence = body.get("sequence")
    if not isinstance(raw_sequence, str) or not raw_sequence.strip():
        raise BatchError("invalid_batch", "Batch sequence is required.", status=400)
    try:
        sequence = store.validate_name(raw_sequence.strip())
    except ValueError as exc:
        raise BatchError("invalid_batch", str(exc), status=400) from exc

    project_id = body.get("project_id")
    if project_id is None:
        project_id = ""
    elif not isinstance(project_id, str):
        raise BatchError("invalid_batch", "Batch project_id must be a string.", status=400)
    project_id = project_id.strip()

    title = body.get("title")
    if title is None:
        title = ""
    elif not isinstance(title, str):
        raise BatchError("invalid_batch", "Batch title must be a string.", status=400)

    mode = body.get("mode")
    if mode not in VALID_MODES:
        raise BatchError("invalid_batch", f"Batch mode must be one of {sorted(VALID_MODES)}.", status=400)

    timeline_node = body.get("timeline_node")
    if not isinstance(timeline_node, str) or not timeline_node.strip():
        raise BatchError("invalid_batch", "Batch timeline_node is required.", status=400)
    timeline_node = timeline_node.strip()

    prompt = body.get("prompt")
    if not isinstance(prompt, dict) or not prompt:
        raise BatchError("invalid_batch", "Batch prompt must be a non-empty JSON object.", status=400)
    target_node = prompt.get(timeline_node)
    if not isinstance(target_node, dict) or target_node.get("class_type") != "H3C_Timeline":
        raise BatchError(
            "invalid_batch",
            f"Prompt node {timeline_node!r} must be an H3C_Timeline node.",
            status=400,
        )
    target_inputs = target_node.get("inputs")
    if not isinstance(target_inputs, dict) or not isinstance(target_inputs.get("timeline"), str):
        raise BatchError(
            "invalid_batch",
            f"Prompt node {timeline_node!r} must have a JSON string 'timeline' input.",
            status=400,
        )

    raw_context_frames = body.get("context_frames")
    if raw_context_frames is None:
        context_frames = _resolve_context_frames(prompt, timeline_node)
    elif _is_int(raw_context_frames) and raw_context_frames >= 0:
        context_frames = raw_context_frames
    else:
        raise BatchError("invalid_batch", "Batch context_frames must be a nonnegative integer.", status=400)

    outputs = body.get("outputs")
    if not isinstance(outputs, list) or not outputs or not all(isinstance(o, str) and o.strip() for o in outputs):
        raise BatchError("invalid_batch", "Batch outputs must be a non-empty list of node IDs.", status=400)
    outputs = [o.strip() for o in outputs]

    workflow = body.get("workflow")
    if workflow is not None and not isinstance(workflow, dict):
        raise BatchError("invalid_batch", "Batch workflow metadata must be a JSON object or null.", status=400)

    raw_base = body.get("base_timeline")
    if raw_base is None:
        try:
            base_timeline = json.loads(target_inputs["timeline"])
        except (TypeError, ValueError) as exc:
            raise BatchError("invalid_batch", "Prompt timeline input is not valid JSON.", status=400) from exc
    elif isinstance(raw_base, str):
        try:
            base_timeline = json.loads(raw_base)
        except (TypeError, ValueError) as exc:
            raise BatchError("invalid_batch", "Batch base_timeline is not valid JSON.", status=400) from exc
    elif isinstance(raw_base, dict):
        base_timeline = copy.deepcopy(raw_base)
    else:
        raise BatchError("invalid_batch", "Batch base_timeline must be a JSON object or string.", status=400)
    if not isinstance(base_timeline, dict) or not isinstance(base_timeline.get("boxes"), list):
        raise BatchError("invalid_batch", "Batch base_timeline must contain a 'boxes' list.", status=400)

    raw_keep_seeds = body.get("keep_seeds", False)
    if type(raw_keep_seeds) is not bool:
        raise BatchError("invalid_batch", "Batch keep_seeds must be a boolean.", status=400)

    raw_steps = body.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise BatchError("invalid_batch", "Batch steps must be a non-empty list.", status=400)

    last_idx = len(raw_steps) - 1
    steps: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_steps):
        if not isinstance(raw, dict):
            raise BatchError("invalid_batch", f"Batch step {idx + 1} must be a JSON object.", status=400)
        if mode == "unrendered":
            kind = raw.get("kind", "next")
            if kind != "next":
                raise BatchError(
                    "invalid_batch",
                    f"Unrendered batch step {idx + 1} must have kind 'next', got {kind!r}.",
                    status=400,
                )
            raw_step_keep_seed = raw.get("keep_seed")
            if raw_step_keep_seed is not None and type(raw_step_keep_seed) is not bool:
                raise BatchError(
                    "invalid_batch",
                    f"Batch step {idx + 1} keep_seed must be a boolean.",
                    status=400,
                )
            step_keep_seed = bool(raw_keep_seeds or raw_step_keep_seed)
            step_entry = {
                "index": idx,
                "kind": "next",
                "id": None,
                "number": None,
                "box_id": None,
                "box_number": None,
                "label": str(raw.get("label") or f"Run {idx + 1}"),
                "role": "unrendered",
                "reason": "",
                "unfreeze_ending": False,
                "defer_full_video": idx < last_idx,
                "state": "pending",
                "prompt_id": None,
                "error": None,
            }
            if step_keep_seed:
                step_entry["keep_seed"] = True
            steps.append(step_entry)
            continue

        kind = raw.get("kind")
        if kind not in ("box", "layer", "bridge"):
            raise BatchError(
                "invalid_batch",
                f"Batch step {idx + 1} has unsupported kind {kind!r}.",
                status=400,
            )
        step_id = raw.get("id")
        if not isinstance(step_id, str) or not step_id.strip():
            raise BatchError("invalid_batch", f"Batch step {idx + 1} requires a non-empty 'id'.", status=400)
        step_id = step_id.strip()
        box_id = raw.get("box_id")
        if kind == "layer":
            if not isinstance(box_id, str) or not box_id.strip():
                raise BatchError("invalid_batch", f"Layer batch step {idx + 1} requires 'box_id'.", status=400)
            box_id = box_id.strip()
        else:
            box_id = box_id.strip() if isinstance(box_id, str) and box_id.strip() else None

        number = raw.get("number")
        box_number = raw.get("box_number")
        if kind == "box":
            default_label = f"Clip {number or step_id}"
        elif kind == "layer":
            default_label = f"Clip {box_number or box_id} · {step_id}"
        else:
            default_label = f"Bridge before Clip {number or step_id}"

        raw_step_keep_seed = raw.get("keep_seed")
        if raw_step_keep_seed is not None and type(raw_step_keep_seed) is not bool:
            raise BatchError(
                "invalid_batch",
                f"Batch step {idx + 1} keep_seed must be a boolean.",
                status=400,
            )
        step_keep_seed = raw_keep_seeds if raw_step_keep_seed is None else raw_step_keep_seed

        step_entry = {
            "index": idx,
            "kind": kind,
            "id": step_id,
            "number": number,
            "box_id": box_id,
            "box_number": box_number,
            "label": str(raw.get("label") or default_label),
            "role": str(raw.get("role") or ""),
            "reason": str(raw.get("reason") or ""),
            "unfreeze_ending": bool(raw.get("unfreeze_ending", False)) if kind == "box" else False,
            "defer_full_video": bool(raw.get("defer_full_video", idx < last_idx)),
            "state": "pending",
            "prompt_id": None,
            "error": None,
        }
        if step_keep_seed:
            step_entry["keep_seed"] = True
        steps.append(step_entry)

    return {
        "sequence": sequence,
        "project_id": project_id,
        "title": title,
        "mode": mode,
        "timeline_node": timeline_node,
        "context_frames": context_frames,
        "keep_seeds": raw_keep_seeds,
        "graph": {
            "prompt": copy.deepcopy(prompt),
            "outputs": outputs,
            "workflow": copy.deepcopy(workflow) if workflow is not None else None,
        },
        "base_timeline": base_timeline,
        "steps": steps,
    }


def _find_active_batch_for_sequence(sequence: str) -> dict[str, Any] | None:
    with studio_db.connect() as db:
        row = db.execute(
            """
            SELECT * FROM studio_batches
            WHERE sequence = ? AND state IN ('queued', 'running', 'paused')
            LIMIT 1
            """,
            (sequence,),
        ).fetchone()
    return public_summary(dict(row), include_steps=True) if row is not None else None


_ACTIVE_STATUS_SQL = (
    "SELECT id, state, current_index, current_prompt_id, "
    "pause_requested, cancel_requested, completed_steps, total_steps, "
    "sequence, project_id, context_frames "
    "FROM studio_batches "
    "WHERE state IN ('running', 'queued') "
    "ORDER BY CASE WHEN state = 'running' OR current_prompt_id IS NOT NULL THEN 0 ELSE 1 END ASC, created ASC "
    "LIMIT 1"
)


def _get_active_batch_status() -> dict[str, Any] | None:
    """Fetch scalar status columns for the active running batch, or earliest queued batch."""
    with studio_db.connect() as db:
        row = db.execute(_ACTIVE_STATUS_SQL).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "state": row["state"],
        "current_index": int(row["current_index"] or 0),
        "current_prompt_id": row["current_prompt_id"],
        "pause_requested": bool(row["pause_requested"]),
        "cancel_requested": bool(row["cancel_requested"]),
        "completed_steps": int(row["completed_steps"] or 0),
        "total_steps": int(row["total_steps"] or 0),
        "sequence": row["sequence"],
        "project_id": row["project_id"] or "",
        "context_frames": int(row["context_frames"]) if row["context_frames"] is not None else 39,
    }


def _list_unfinished_batches() -> list[dict[str, Any]]:
    with studio_db.connect() as db:
        rows = db.execute(
            "SELECT * FROM studio_batches WHERE state IN ('queued', 'running') ORDER BY created ASC"
        ).fetchall()
    return [public_summary(dict(row), include_steps=True) for row in rows]


def _safe_memory_sources(parsed, idx: int) -> list[tuple[int, Any, Any]]:
    try:
        return list(rules.memory_sources(parsed, idx))
    except ValueError:
        return []


def _parse_timeline_safely(base_timeline: dict[str, Any]):
    try:
        return rules.parse(_encode_json(base_timeline))
    except (ValueError, TypeError):
        return None


def _continuing_follower_id(
    box_id: str,
    base_timeline: dict[str, Any],
    box_meta: dict[str, Any] | None = None,
) -> str | None:
    if isinstance(box_meta, dict):
        meta = box_meta.get(box_id)
        if isinstance(meta, dict) and meta.get("following_id"):
            return str(meta["following_id"])
    boxes = base_timeline.get("boxes") if isinstance(base_timeline, dict) else None
    if not isinstance(boxes, list):
        return None
    idx = next((i for i, b in enumerate(boxes) if isinstance(b, dict) and b.get("id") == box_id), -1)
    if idx < 0:
        return None
    after = _tracks_following_index(base_timeline, idx)
    if after is None or _is_fresh(base_timeline, after):
        return None
    after_box = boxes[after] if 0 <= after < len(boxes) else None
    if isinstance(after_box, dict) and isinstance(after_box.get("id"), str):
        return after_box["id"]
    return None


def _unrendered_step_for_prepare(
    item: dict[str, Any],
    window: list[dict[str, Any]],
    base_timeline: dict[str, Any],
    box_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prepared_item = dict(item)
    if prepared_item.get("kind") != "box" or not prepared_item.get("unfreeze_ending"):
        prepared_item.pop("unfreeze_ending", None)
        return prepared_item
    box_id = prepared_item.get("id")
    following_id = (
        _continuing_follower_id(box_id, base_timeline, box_meta)
        if isinstance(box_id, str) and box_id
        else None
    )
    window_box_ids = {
        s.get("id")
        for s in window[1:]
        if isinstance(s, dict) and s.get("kind") == "box" and isinstance(s.get("id"), str)
    }
    if following_id and following_id in window_box_ids:
        prepared_item["unfreeze_ending"] = True
    else:
        prepared_item.pop("unfreeze_ending", None)
    return prepared_item


def _find_dependent_steps(
    skipped_box_ids: set[str],
    candidate_steps: list[dict[str, Any]],
    base_timeline: dict[str, Any],
    plan: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return candidate steps that depend on any clip in `skipped_box_ids`."""
    if not skipped_box_ids or not candidate_steps:
        return []

    box_deps: dict[str, list[tuple[str, str]]] = {}

    def _add_dep(upstream_id: str, downstream_id: str, reason: str) -> None:
        if not upstream_id or not downstream_id or upstream_id == downstream_id:
            return
        box_deps.setdefault(upstream_id, []).append((downstream_id, reason))

    box_meta = (plan.get("box_meta") or {}) if isinstance(plan, dict) else {}
    if isinstance(box_meta, dict):
        for bid, meta in box_meta.items():
            if not isinstance(meta, dict):
                continue
            for pre in meta.get("upstream_prerequisites") or ():
                if isinstance(pre, dict) and isinstance(pre.get("id"), str):
                    _add_dep(pre["id"], bid, str(pre.get("reason") or "upstream prerequisite"))
            for dep_id in meta.get("required_continuations") or ():
                if isinstance(dep_id, str):
                    _add_dep(bid, dep_id, str(meta.get("incompatible_reason") or "required continuation"))
            for dep in meta.get("memory_loop_dependents") or ():
                if isinstance(dep, dict) and isinstance(dep.get("id"), str):
                    _add_dep(bid, dep["id"], str(dep.get("reason") or dep.get("kind") or "dependent clip"))

    parsed = _parse_timeline_safely(base_timeline)
    bridge_prev_by_id: dict[str, str | None] = {}
    if isinstance(plan, dict):
        for bmeta in plan.get("bridges_meta") or ():
            if isinstance(bmeta, dict) and isinstance(bmeta.get("id"), str):
                bridge_prev_by_id[bmeta["id"]] = bmeta.get("prev_id")

    if parsed is not None:
        for idx, box in enumerate(parsed.boxes):
            after = rules.following_index(parsed, idx)
            if after is not None and not rules.is_fresh(parsed, after):
                _add_dep(box.id, parsed.boxes[after].id, f"Continues from Clip {idx + 1}")
            for src_idx, _, _ in _safe_memory_sources(parsed, idx):
                _add_dep(parsed.boxes[src_idx].id, box.id, f"Uses visual memory from Clip {src_idx + 1}")
        first_idx = rules.first_clip_index(parsed)
        if first_idx is not None:
            first_id = parsed.boxes[first_idx].id
            for other_idx, other_box in enumerate(parsed.boxes):
                if other_idx != first_idx and rules.is_loop_closing(parsed, other_idx):
                    _add_dep(first_id, other_box.id, f"Loops to Clip {first_idx + 1}")
        id_to_idx = {box.id: idx for idx, box in enumerate(parsed.boxes)}
        for bridge in parsed.all_bridges:
            if not isinstance(bridge, dict) or bridge.get("bypass") is True:
                continue
            before_id = bridge.get("before")
            if not isinstance(before_id, str) or before_id in bridge_prev_by_id:
                continue
            b_idx = id_to_idx.get(before_id)
            if b_idx is not None:
                prev_idx = rules.previous_index(parsed, b_idx)
                bridge_prev_by_id[before_id] = parsed.boxes[prev_idx].id if prev_idx is not None else None

    # Compute transitive box dependency closure starting from skipped_box_ids.
    affected_boxes: dict[str, str] = {}
    queue = list(skipped_box_ids)
    while queue:
        cur = queue.pop(0)
        for dep_id, reason in box_deps.get(cur, ()):
            if dep_id in skipped_box_ids or dep_id in affected_boxes:
                continue
            affected_boxes[dep_id] = reason
            queue.append(dep_id)

    layer_owner_by_id: dict[str, str] = {}
    if isinstance(plan, dict):
        for lmeta in plan.get("layers_meta") or ():
            if isinstance(lmeta, dict) and isinstance(lmeta.get("id"), str) and isinstance(lmeta.get("box_id"), str):
                layer_owner_by_id[lmeta["id"]] = lmeta["box_id"]

    blocked: list[dict[str, Any]] = []
    for step in candidate_steps:
        if not isinstance(step, dict):
            continue
        kind = step.get("resolved_kind") or step.get("kind")
        sid = step.get("id")
        if kind == "box" and isinstance(sid, str) and sid in affected_boxes:
            blocked.append({
                "kind": "box",
                "id": sid,
                "number": step.get("number"),
                "label": str(step.get("label") or f"Clip {step.get('number') or sid}"),
                "reason": affected_boxes[sid],
            })
        elif kind == "layer" and isinstance(sid, str):
            owner_box_id = step.get("box_id") or layer_owner_by_id.get(sid)
            if isinstance(owner_box_id, str) and (owner_box_id in skipped_box_ids or owner_box_id in affected_boxes):
                box_label = f"Clip {step.get('box_number') or owner_box_id}"
                reason = (
                    f"Belongs to skipped {box_label}"
                    if owner_box_id in skipped_box_ids
                    else f"Belongs to dependent {box_label} ({affected_boxes[owner_box_id]})"
                )
                blocked.append({
                    "kind": "layer",
                    "id": sid,
                    "box_id": owner_box_id,
                    "box_number": step.get("box_number"),
                    "label": str(step.get("label") or f"{box_label} · {sid}"),
                    "reason": reason,
                })
        elif kind == "bridge" and isinstance(sid, str):
            prev_id = bridge_prev_by_id.get(sid)
            if prev_id is None and isinstance(base_timeline, dict):
                boxes = base_timeline.get("boxes") or []
                b_idx = next((i for i, b in enumerate(boxes) if isinstance(b, dict) and b.get("id") == sid), -1)
                if b_idx >= 0:
                    p_idx = (
                        _tracks_previous_index(base_timeline, b_idx, adjacent=True)
                        if _tracks_enabled(base_timeline)
                        else (b_idx - 1 if b_idx > 0 else None)
                    )
                    if p_idx is not None and 0 <= p_idx < len(boxes) and isinstance(boxes[p_idx], dict):
                        prev_id = boxes[p_idx].get("id")
            touches_skipped = sid in skipped_box_ids or (prev_id is not None and prev_id in skipped_box_ids)
            touches_affected = sid in affected_boxes or (prev_id is not None and prev_id in affected_boxes)
            if touches_skipped or touches_affected:
                blocked.append({
                    "kind": "bridge",
                    "id": sid,
                    "number": step.get("number"),
                    "label": str(step.get("label") or f"Bridge before Clip {step.get('number') or sid}"),
                    "reason": "Connects to skipped clip" if touches_skipped else "Connects to dependent clip",
                })
    return blocked


class StudioBatchRunner:
    """Server-owned FIFO coordinator for multi-step Studio batch renders."""

    def __init__(self, instance, *, poll_interval: float = 1.0, validator=None) -> None:
        self.instance = instance
        self._poll_interval = float(poll_interval)
        self._validator = validator
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._closing = False
        self._missing_strikes: dict[str, int] = {}
        self._running_step_marked: dict[str, tuple[int, str]] = {}
        self._queued_step_marked: dict[str, tuple[int, str]] = {}
        self._uncommitted_step_mutations: dict[
            tuple[str, int, str], tuple[dict[str, Any], dict[str, Any] | None]
        ] = {}
        self._submit_errors: dict[tuple[str, int, str], str] = {}
        self._draft_tasks: dict[str, set[tuple[asyncio.Task, threading.Event]]] = {}
        self._draft_tasks_lock = threading.Lock()

    def _drop_uncommitted_mutations(self, batch_id: str) -> None:
        for key in [k for k in self._uncommitted_step_mutations if k[0] == batch_id]:
            self._uncommitted_step_mutations.pop(key, None)

    def _drop_submit_errors(self, batch_id: str) -> None:
        for key in [k for k in self._submit_errors if k[0] == batch_id]:
            self._submit_errors.pop(key, None)

    def _clear_batch_runtime_state(self, batch_id: str) -> None:
        self._missing_strikes.pop(batch_id, None)
        self._running_step_marked.pop(batch_id, None)
        self._queued_step_marked.pop(batch_id, None)
        self._drop_uncommitted_mutations(batch_id)
        self._drop_submit_errors(batch_id)

    async def _write_back_step_mutation(
        self,
        batch: dict[str, Any],
        mutation: dict[str, Any] | None,
    ) -> None:
        if not mutation or not batch.get("project_id"):
            return
        try:
            await asyncio.to_thread(
                merge_step_mutation_to_project,
                batch["project_id"],
                batch["sequence"],
                mutation,
            )
        except Exception:
            logger.exception(
                "studio_batches: write-back failed for %s (sequence %r)",
                batch["project_id"],
                batch["sequence"],
            )

    def has_active_draft_tasks(self, sequence_or_folder: str) -> bool:
        """Thread-safely return True if any unfinished draft build task targets `sequence_or_folder`."""
        if not isinstance(sequence_or_folder, str) or not sequence_or_folder.strip():
            return False
        is_path = os.sep in sequence_or_folder or (bool(os.altsep) and os.altsep in sequence_or_folder)
        target_norm = os.path.normcase(os.path.normpath(sequence_or_folder))
        target_real = None
        seq_root = None
        if is_path:
            seq_root = continuity.sequences_root()
            try:
                target_real = os.path.normcase(os.path.realpath(sequence_or_folder))
            except OSError:
                target_real = None

        with self._draft_tasks_lock:
            snapshot = [(seq, list(entries)) for seq, entries in self._draft_tasks.items()]

        for seq, entries in snapshot:
            if not _matches_sequence_target(
                seq,
                is_path=is_path,
                target_norm=target_norm,
                target_real=target_real,
                seq_root=seq_root,
            ):
                continue
            for task, _cancel_event in entries:
                if task is not None and not task.done():
                    return True
        return False

    def _cancel_draft_tasks(self, sequence: str) -> list[asyncio.Task]:
        """Signal cancellation on all active draft build tasks for `sequence`.

        Leaves active entries in `self._draft_tasks` until each `task.done()`
        completes so concurrent `resume_batch`, `create_batch`,
        `_schedule_draft_video_build`, or `close()` calls still observe and
        await every in-flight worker thread even if an unstarted successor task
        is cancelled before its first event-loop step.
        """
        if not sequence:
            return []
        active: list[asyncio.Task] = []
        with self._draft_tasks_lock:
            entries = self._draft_tasks.get(sequence)
            if not entries:
                return []
            for entry in list(entries):
                task, cancel_event = entry
                cancel_event.set()
                if task.done():
                    entries.discard(entry)
                else:
                    task.cancel()
                    active.append(task)
            if not entries:
                self._draft_tasks.pop(sequence, None)
        return active

    @staticmethod
    async def _await_draft_tasks_shielded(tasks: list[asyncio.Task]) -> None:
        """Await all `tasks` via `asyncio.shield` until done without forwarding cancellation."""
        for task in tasks:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    if task.done():
                        break
                    raise
                except Exception:
                    break

    def _schedule_draft_video_build(
        self,
        batch: dict[str, Any],
        *,
        completed_steps: int | None = None,
    ) -> None:
        """Schedule a non-blocking background draft video build when at least one step completed."""
        if self._closing:
            return
        done_count = int(batch.get("completed_steps") or 0) if completed_steps is None else int(completed_steps)
        sequence = str(batch.get("sequence") or "").strip()
        if done_count <= 0 or not sequence:
            return
        base_timeline = _decode_json(batch.get("base_timeline_json"), None)
        project_id = str(batch.get("project_id") or "").strip()
        settings = _resolve_chain_settings(
            batch.get("graph_json"),
            str(batch.get("timeline_node") or ""),
            fallback_context_frames=batch.get("context_frames"),
        )
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        prev_tasks = self._cancel_draft_tasks(sequence)
        cancel_event = threading.Event()
        task = loop.create_task(
            self._run_draft_video_build(
                sequence=sequence,
                project_id=project_id,
                base_timeline=copy.deepcopy(base_timeline) if isinstance(base_timeline, dict) else None,
                settings=settings,
                cancel_event=cancel_event,
                prev_tasks=prev_tasks,
            ),
            name=f"h3c-draft-video-{batch.get('id', 'batch')}",
        )
        entry = (task, cancel_event)
        with self._draft_tasks_lock:
            self._draft_tasks.setdefault(sequence, set()).add(entry)

        def _cleanup(_done_task: asyncio.Task) -> None:
            with self._draft_tasks_lock:
                entries = self._draft_tasks.get(sequence)
                if entries is not None:
                    entries.discard(entry)
                    if not entries:
                        self._draft_tasks.pop(sequence, None)

        task.add_done_callback(_cleanup)

    async def _run_draft_video_build(
        self,
        *,
        sequence: str,
        project_id: str,
        base_timeline: dict[str, Any] | None,
        settings: dict[str, Any],
        cancel_event: threading.Event,
        prev_tasks: list[asyncio.Task] | None = None,
    ) -> None:
        """Run timeline_node.request_video_build(quality='draft') outside runner and sequence locks."""
        from . import takes, timeline_node

        try:
            if prev_tasks:
                cur_task = asyncio.current_task()
                for prev_task in prev_tasks:
                    while not prev_task.done():
                        try:
                            await asyncio.shield(prev_task)
                        except asyncio.CancelledError:
                            if not prev_task.done() or (cur_task is not None and cur_task.cancelling() > 0):
                                cancel_event.set()
                            if prev_task.done():
                                break
                        except Exception:
                            break
            if self._closing or cancel_event.is_set():
                return
            timeline_doc = base_timeline
            if project_id:
                latest = await asyncio.to_thread(project_store.load_current, project_id)
                if self._closing or cancel_event.is_set():
                    return
                if (
                    latest is not None
                    and (latest.get("sequence") or "") == sequence
                    and isinstance(latest.get("timeline"), dict)
                ):
                    timeline_doc = latest["timeline"]
            if (
                self._closing
                or cancel_event.is_set()
                or not isinstance(timeline_doc, dict)
                or not timeline_doc.get("boxes")
            ):
                return
            body = {
                "name": sequence,
                "timeline": _encode_json(timeline_doc),
                "settings": dict(settings),
                "quality": "draft",
            }

            thread_future = asyncio.ensure_future(
                asyncio.to_thread(
                    timeline_node.request_video_build,
                    body,
                    cancelled=cancel_event,
                )
            )
            cancelled_exc: asyncio.CancelledError | None = None
            while not thread_future.done():
                try:
                    await asyncio.shield(thread_future)
                except asyncio.CancelledError as exc:
                    cancel_event.set()
                    cancelled_exc = exc
                except Exception:
                    if cancelled_exc is not None:
                        break
                    raise
            if cancelled_exc is not None:
                if not thread_future.cancelled():
                    thread_future.exception()
                raise cancelled_exc
            result = thread_future.result()
            if isinstance(result, dict) and not result.get("ok"):
                logger.debug(
                    "studio_batches: background draft video build for %r returned error: %s",
                    sequence,
                    result.get("error"),
                )
        except (asyncio.CancelledError, takes.RequestCancelled):
            cancel_event.set()
            return
        except Exception:
            logger.debug(
                "studio_batches: background draft video build failed for %r",
                sequence,
                exc_info=True,
            )

    def _emit_updated(self, summary: dict[str, Any], *, step_completed: bool = False) -> None:
        send = getattr(self.instance, "send_sync", None)
        if not callable(send):
            return
        payload = {
            "batch_id": summary["id"],
            "sequence": summary["sequence"],
            "project_id": summary["project_id"],
            "state": summary["state"],
            "mode": summary["mode"],
            "current_index": summary["current_index"],
            "completed_steps": summary["completed_steps"],
            "total_steps": summary["total_steps"],
            "current_prompt_id": summary["current_prompt_id"],
            "current_label": summary["current_label"],
            "current_step": summary.get("current_step"),
            "pause_requested": summary["pause_requested"],
            "pause_reason": summary["pause_reason"],
            "step_completed": bool(step_completed),
            "error": summary["error"],
        }
        try:
            send("h3c-batch-updated", payload, None)
        except TypeError:
            try:
                send("h3c-batch-updated", payload)
            except Exception:
                logger.debug("studio_batches: failed to broadcast h3c-batch-updated", exc_info=True)
        except Exception:
            logger.debug("studio_batches: failed to broadcast h3c-batch-updated", exc_info=True)

    def _inspect_prompt(self, prompt_id: str) -> tuple[str, dict[str, Any] | None]:
        queue = self.instance.prompt_queue
        lock = getattr(queue, "mutex", None)
        if lock is not None:
            with lock:
                return _inspect_prompt_unlocked(queue, prompt_id)
        return _inspect_prompt_unlocked(queue, prompt_id)

    def _request_batch_plan(
        self,
        graph: dict[str, Any],
        base_timeline: dict[str, Any],
        sequence: str,
        timeline_node: str,
        context_frames: int,
        *,
        selected_outdated: list[str] | None = None,
    ) -> dict[str, Any]:
        settings = {key: None for key in _SETTING_KEYS}
        target_node = (graph.get("prompt") or {}).get(timeline_node)
        target_inputs = target_node.get("inputs") if isinstance(target_node, dict) else None
        ctx_input = target_inputs.get("context_frames") if isinstance(target_inputs, dict) else None
        settings["context_frames"] = None if isinstance(ctx_input, list) else context_frames
        plan_body = {
            "name": sequence,
            "timeline": _encode_json(base_timeline),
            "settings": settings,
            "workflow": graph.get("prompt") or {},
            "timeline_node": timeline_node,
            "selected_outdated": [] if selected_outdated is None else list(selected_outdated),
        }
        plan = batch_plan.request(plan_body)
        if not isinstance(plan, dict) or not plan.get("ok"):
            message = plan.get("error") if isinstance(plan, dict) else None
            raise BatchError(
                "batch_plan_failed",
                str(message or "Could not inspect unrendered items."),
                status=400,
            )
        return plan

    def _resolve_unrendered_plan(
        self,
        graph: dict[str, Any],
        base_timeline: dict[str, Any],
        sequence: str,
        timeline_node: str,
        context_frames: int,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        plan = self._request_batch_plan(
            graph,
            base_timeline,
            sequence,
            timeline_node,
            context_frames,
            selected_outdated=[],
        )
        skip_blocked = plan.get("skip_outdated_blocked")
        blockers = list(skip_blocked.get("blockers") or []) if isinstance(skip_blocked, dict) else []
        if blockers:
            reasons = "; ".join(
                str(b.get("message") or f"Clip {b.get('number') or b.get('id')} must re-render first")
                for b in blockers
                if isinstance(b, dict)
            )
            raise BatchError(
                "skip_outdated_blocked",
                f"Cannot render unrendered clips while outdated prerequisites exist: {reasons}",
                status=409,
                details={
                    "blockers": blockers,
                    "skip_outdated_blocked": {"blocked": True, "blockers": blockers},
                },
            )
        steps = plan.get("steps") or []
        unrendered = [s for s in steps if isinstance(s, dict) and s.get("role") == "unrendered"]
        return plan, unrendered

    def _resolve_unrendered_items(
        self,
        graph: dict[str, Any],
        base_timeline: dict[str, Any],
        sequence: str,
        timeline_node: str,
        context_frames: int,
    ) -> list[dict[str, Any]]:
        _, unrendered = self._resolve_unrendered_plan(
            graph,
            base_timeline,
            sequence,
            timeline_node,
            context_frames,
        )
        return unrendered

    def _validate_steps_batch_plan(
        self,
        graph: dict[str, Any],
        base_timeline: dict[str, Any],
        sequence: str,
        timeline_node: str,
        context_frames: int,
        steps: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Validate every step in an explicit `steps` batch against eligibility and planner rules."""
        prepared0: dict[str, Any] | None = None
        for idx, step in enumerate(steps):
            prepared = prepare_batch_step(
                base_timeline,
                step,
                context_frames=context_frames,
            )
            if idx == 0:
                prepared0 = prepared

        plan = self._request_batch_plan(
            graph,
            base_timeline,
            sequence,
            timeline_node,
            context_frames,
            selected_outdated=[],
        )
        box_meta = plan.get("box_meta") or {}
        if not isinstance(box_meta, dict):
            box_meta = {}
        parsed = _parse_timeline_safely(base_timeline)
        idx_by_box_id = (
            {box.id: idx for idx, box in enumerate(parsed.boxes)}
            if parsed is not None
            else {}
        )

        box_first_pos: dict[str, int] = {}
        box_last_pos: dict[str, int] = {}
        for idx, step in enumerate(steps):
            if step.get("kind") == "box" and isinstance(step.get("id"), str):
                bid = step["id"]
                box_first_pos.setdefault(bid, idx)
                box_last_pos[bid] = idx

        for idx, step in enumerate(steps):
            if step.get("kind") != "box":
                continue
            box_id = step.get("id")
            meta = box_meta.get(box_id) if isinstance(box_id, str) else None
            if not isinstance(meta, dict):
                continue
            clip_num = meta.get("number") or step.get("number") or box_id

            # 1) Planner-reported upstream prerequisites (outdated clips).
            for pre in meta.get("upstream_prerequisites") or ():
                if not isinstance(pre, dict):
                    continue
                pre_id = pre.get("id")
                if not isinstance(pre_id, str):
                    continue
                if pre_id not in box_first_pos or box_first_pos[pre_id] >= idx:
                    pre_num = pre.get("number") or (box_meta.get(pre_id) or {}).get("number") or pre_id
                    reason = pre.get("reason") or "upstream prerequisite"
                    raise BatchError(
                        "batch_plan_invalid",
                        f"Clip {clip_num} requires Clip {pre_num} to render before it ({reason}).",
                        status=409,
                        details={
                            "step_index": idx,
                            "box_id": box_id,
                            "missing_prerequisite": {
                                "id": pre_id,
                                "number": pre_num,
                                "reason": reason,
                            },
                        },
                    )

            # 2) Unrendered (pending) structural upstream prerequisites.
            if parsed is not None and box_id in idx_by_box_id:
                b_idx = idx_by_box_id[box_id]
                if not rules.is_fresh(parsed, b_idx):
                    prev_idx = rules.previous_index(parsed, b_idx)
                    if prev_idx is not None:
                        prev_id = parsed.boxes[prev_idx].id
                        if (box_meta.get(prev_id) or {}).get("status") == "pending":
                            if prev_id not in box_first_pos or box_first_pos[prev_id] >= idx:
                                raise BatchError(
                                    "batch_plan_invalid",
                                    f"Clip {b_idx + 1} continues from unrendered Clip {prev_idx + 1}, which must render before it.",
                                    status=409,
                                    details={
                                        "step_index": idx,
                                        "box_id": box_id,
                                        "missing_prerequisite": {
                                            "id": prev_id,
                                            "number": prev_idx + 1,
                                            "reason": "Unrendered continuing predecessor",
                                        },
                                    },
                                )
                for src_idx, _, _ in _safe_memory_sources(parsed, b_idx):
                    src_id = parsed.boxes[src_idx].id
                    if (box_meta.get(src_id) or {}).get("status") == "pending":
                        if src_id not in box_first_pos or box_first_pos[src_id] >= idx:
                            raise BatchError(
                                "batch_plan_invalid",
                                f"Clip {b_idx + 1} uses visual memory from unrendered Clip {src_idx + 1}, which must render before it.",
                                status=409,
                                details={
                                    "step_index": idx,
                                    "box_id": box_id,
                                    "missing_prerequisite": {
                                        "id": src_id,
                                        "number": src_idx + 1,
                                        "reason": "Unrendered visual memory source",
                                    },
                                },
                            )
                if rules.is_loop_closing(parsed, b_idx):
                    first_idx = rules.first_clip_index(parsed)
                    if first_idx is not None and first_idx != b_idx:
                        first_id = parsed.boxes[first_idx].id
                        if (box_meta.get(first_id) or {}).get("status") == "pending":
                            if first_id not in box_first_pos or box_first_pos[first_id] >= idx:
                                raise BatchError(
                                    "batch_plan_invalid",
                                    f"Clip {b_idx + 1} loops to unrendered Clip {first_idx + 1}, which must render before it.",
                                    status=409,
                                    details={
                                        "step_index": idx,
                                        "box_id": box_id,
                                        "missing_prerequisite": {
                                            "id": first_id,
                                            "number": first_idx + 1,
                                            "reason": "Unrendered loop target",
                                        },
                                    },
                                )

            # 3) Required downstream continuations for incompatible rebuilds.
            if meta.get("incompatible_rebuild"):
                for dep_id in meta.get("required_continuations") or ():
                    if not isinstance(dep_id, str):
                        continue
                    if dep_id not in box_last_pos or box_last_pos[dep_id] <= idx:
                        dep_num = (box_meta.get(dep_id) or {}).get("number") or dep_id
                        reason = meta.get("incompatible_reason") or "incompatible rebuild"
                        raise BatchError(
                            "batch_plan_invalid",
                            f"Clip {clip_num} requires continuing follower Clip {dep_num} to render after it ({reason}).",
                            status=409,
                            details={
                                "step_index": idx,
                                "box_id": box_id,
                                "missing_continuation": {
                                    "id": dep_id,
                                    "number": dep_num,
                                    "reason": reason,
                                },
                            },
                        )

            # 4) unfreeze_ending consistency when a saved continuing follower exists.
            following_id = meta.get("following_id")
            if isinstance(following_id, str) and following_id:
                follower_scheduled_after = following_id in box_last_pos and box_last_pos[following_id] > idx
                step_unfreeze = bool(step.get("unfreeze_ending", False))
                if step_unfreeze != follower_scheduled_after:
                    f_num = (box_meta.get(following_id) or {}).get("number") or following_id
                    if follower_scheduled_after:
                        msg = (
                            f"Clip {clip_num} must set unfreeze_ending=True because "
                            f"continuing follower Clip {f_num} renders later in this batch."
                        )
                    else:
                        msg = (
                            f"Clip {clip_num} cannot set unfreeze_ending=True because "
                            f"continuing follower Clip {f_num} is not scheduled after it in this batch."
                        )
                    raise BatchError(
                        "batch_plan_invalid",
                        msg,
                        status=409,
                        details={
                            "step_index": idx,
                            "box_id": box_id,
                            "following_id": following_id,
                            "expected_unfreeze_ending": follower_scheduled_after,
                        },
                    )

        assert prepared0 is not None
        return prepared0

    async def _validate_step_prompt(
        self,
        *,
        batch_id: str,
        sequence: str,
        step_index: int,
        graph: dict[str, Any],
        timeline_node: str,
        prepared: dict[str, Any],
    ) -> dict[str, Any]:
        prompt = copy.deepcopy(graph.get("prompt") or {})
        outputs = list(graph.get("outputs") or [])
        workflow_meta = copy.deepcopy(graph.get("workflow"))

        target = prompt.get(timeline_node)
        if not isinstance(target, dict) or target.get("class_type") != "H3C_Timeline":
            raise BatchError(
                "invalid_batch",
                f"Prompt node {timeline_node!r} must be an H3C_Timeline node.",
                status=422,
            )
        inputs = target.setdefault("inputs", {})
        if not isinstance(inputs.get("timeline"), str):
            raise BatchError(
                "invalid_batch",
                f"Prompt node {timeline_node!r} must have a JSON string 'timeline' input.",
                status=422,
            )

        effective_tl = copy.deepcopy(prepared["timeline"])
        for key in _TRANSIENT_REQUEST_KEYS:
            effective_tl.pop(key, None)
        effective_tl.update(prepared["request"])
        inputs["timeline"] = _encode_json(effective_tl)

        prompt_id = str(uuid.uuid4())
        extra_data: dict[str, Any] = {
            "h3c_batch": {
                "batch_id": batch_id,
                "sequence": sequence,
                "step_index": step_index,
            },
        }
        if workflow_meta is not None:
            extra_data["extra_pnginfo"] = {"workflow": workflow_meta}

        payload = {
            "prompt_id": prompt_id,
            "prompt": prompt,
            "partial_execution_targets": outputs,
            "extra_data": extra_data,
        }
        trigger = getattr(self.instance, "trigger_on_prompt", None)
        if callable(trigger):
            # Suppress story_vram's release-gate hook during validation without touching
            # native_queue._internal_validation so Managed API admission() still runs.
            with story_vram.suppress_prompt_hook():
                data = trigger(payload)
            if not isinstance(data, dict) or not isinstance(data.get("prompt"), dict) or not data["prompt"]:
                raise BatchError(
                    "prompt_rejected",
                    "ComfyUI prompt hooks rejected this batch step.",
                    status=422,
                )
            effective_prompt = data["prompt"]
            effective_outputs = list(data.get("partial_execution_targets") or outputs)
            effective_extra = copy.deepcopy(data.get("extra_data") or extra_data)
            prompt_id = str(data.get("prompt_id") or prompt_id)
        else:
            effective_prompt = prompt
            effective_outputs = outputs
            effective_extra = extra_data

        # Never bind server-side batch prompts to a browser tab client_id.
        effective_extra.pop("client_id", None)

        replace_mgr = getattr(self.instance, "node_replace_manager", None)
        if replace_mgr is not None and callable(getattr(replace_mgr, "apply_replacements", None)):
            replace_mgr.apply_replacements(effective_prompt)

        sensitive: dict[str, Any] = {}
        if self._validator is not None:
            valid = await self._validator(prompt_id, effective_prompt, effective_outputs)
        else:
            import execution

            for key in getattr(execution, "SENSITIVE_EXTRA_DATA_KEYS", ()):
                if key in effective_extra:
                    sensitive[key] = effective_extra.pop(key)
            valid = await execution.validate_prompt(prompt_id, effective_prompt, effective_outputs)

        if not valid or not valid[0]:
            err_obj = _extract_validation_error(
                valid[1] if valid and len(valid) > 1 else None,
                valid[3] if valid and len(valid) > 3 else None,
                step_index=step_index,
            )
            raise BatchError(
                "validation_failed",
                err_obj["message"],
                status=422,
                details={"diagnostics": err_obj},
            )

        outputs_to_execute = list(valid[2]) if len(valid) > 2 and valid[2] is not None else effective_outputs
        return {
            "prompt_id": prompt_id,
            "prompt": effective_prompt,
            "extra_data": effective_extra,
            "outputs_to_execute": outputs_to_execute,
            "sensitive": sensitive,
        }

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._closing = False
        await self.recover_on_startup()
        self._task = asyncio.create_task(self._run(), name="h3c-studio-batches")

    async def _run(self) -> None:
        while not self._closing:
            self._wake.clear()
            try:
                progressed, active = await self._tick_once()
            except Exception:
                logger.exception("studio_batches: tick failed")
                progressed, active = False, True
            if progressed:
                continue
            if self._closing:
                break
            if active:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval)
                except asyncio.TimeoutError:
                    pass
            else:
                await self._wake.wait()

    async def close(self) -> None:
        self._closing = True
        self._wake.set()
        task = self._task
        self._task = None
        if task is not None and task is not asyncio.current_task():
            try:
                await task
            except asyncio.CancelledError:
                pass
        while True:
            bg_tasks: list[asyncio.Task] = []
            with self._draft_tasks_lock:
                for seq, entries in list(self._draft_tasks.items()):
                    for entry in list(entries):
                        bg, cancel_event = entry
                        cancel_event.set()
                        if bg.done():
                            entries.discard(entry)
                        else:
                            bg.cancel()
                            bg_tasks.append(bg)
                    if not entries:
                        self._draft_tasks.pop(seq, None)
            if not bg_tasks:
                break
            await asyncio.gather(*(asyncio.shield(bg) for bg in bg_tasks), return_exceptions=True)

    async def recover_on_startup(self) -> list[dict[str, Any]]:
        """Pause all unfinished running/queued batches on boot without submitting any prompts."""
        recovered: list[dict[str, Any]] = []
        async with self._lock:
            rows = await asyncio.to_thread(_list_unfinished_batches)
            for row in rows:
                steps = copy.deepcopy(row["steps"])
                idx = int(row["current_index"])
                if 0 <= idx < len(steps) and steps[idx].get("state") in ("submitting", "running", "queued"):
                    steps[idx]["state"] = "pending"
                    steps[idx]["prompt_id"] = None
                    steps[idx]["error"] = None
                summary = await asyncio.to_thread(
                    update_batch,
                    row["id"],
                    {
                        "state": "paused",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "server_restarted",
                        "steps": steps,
                    },
                )
                self._clear_batch_runtime_state(row["id"])
                self._emit_updated(summary, step_completed=False)
                recovered.append(summary)
        return recovered

    async def create_batch(
        self,
        body: dict[str, Any],
        *,
        request_key: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Validate Step 0 synchronously, persist a new batch, and kick the coordinator."""
        if not isinstance(body, dict):
            raise BatchError("invalid_batch", "Batch request must be a JSON object.", status=400)

        eff_key = _normalize_request_key(request_key) or _normalize_request_key(body.get("request_key"))
        request_digest = _canonical_request_digest(body) if eff_key is not None else None

        # Fast-path idempotency check BEFORE Step 0 validation (atomic check still runs inside insert_batch).
        if eff_key is not None:
            existing = await asyncio.to_thread(find_by_request_key, eff_key)
            if existing is not None:
                if existing["request_digest"] == request_digest:
                    return public_summary(existing, include_steps=True), False
                raise BatchError(
                    "idempotency_conflict",
                    f"Request key {eff_key!r} was already used with a different batch payload.",
                    status=409,
                )

        normalized = _normalize_create_payload(body)

        # Reject duplicate active batch before spending time validating Step 0.
        existing_active = await asyncio.to_thread(_find_active_batch_for_sequence, normalized["sequence"])
        if existing_active is not None:
            raise BatchError(
                "sequence_batch_active",
                f"Sequence {normalized['sequence']!r} already has an active batch ({existing_active['id']}).",
                status=409,
                details={"batch": existing_active},
            )

        # Synchronous preflight preparation & validation without committing any mutations.
        if normalized["mode"] == "unrendered":
            plan, remaining = await asyncio.to_thread(
                self._resolve_unrendered_plan,
                normalized["graph"],
                normalized["base_timeline"],
                normalized["sequence"],
                normalized["timeline_node"],
                normalized["context_frames"],
            )
            if not remaining:
                raise BatchError("nothing_to_render", "No unrendered items remain to render.", status=400)
            window = remaining[: len(normalized["steps"])]
            step0 = _unrendered_step_for_prepare(
                remaining[0],
                window,
                normalized["base_timeline"],
                plan.get("box_meta") if isinstance(plan, dict) else None,
            )
            defer0 = len(remaining) > 1 and len(normalized["steps"]) > 1
            prepared0 = prepare_batch_step(
                normalized["base_timeline"],
                step0,
                context_frames=normalized["context_frames"],
                defer_full_video=defer0,
                keep_seeds=bool(normalized.get("keep_seeds") or normalized["steps"][0].get("keep_seed", False)),
            )
        else:
            prepared0 = await asyncio.to_thread(
                self._validate_steps_batch_plan,
                normalized["graph"],
                normalized["base_timeline"],
                normalized["sequence"],
                normalized["timeline_node"],
                normalized["context_frames"],
                normalized["steps"],
            )

        batch_id = uuid.uuid4().hex[:16]
        await self._validate_step_prompt(
            batch_id=batch_id,
            sequence=normalized["sequence"],
            step_index=0,
            graph=normalized["graph"],
            timeline_node=normalized["timeline_node"],
            prepared=prepared0,
        )

        # Cancel and await any in-flight draft build for this sequence outside self._lock
        # before inserting and queuing GPU work for the new batch.
        while True:
            drafts_to_await = self._cancel_draft_tasks(normalized["sequence"])
            if not drafts_to_await:
                break
            await self._await_draft_tasks_shielded(drafts_to_await)

        record = {
            "id": batch_id,
            "sequence": normalized["sequence"],
            "project_id": normalized["project_id"],
            "title": normalized["title"],
            "state": "queued",
            "mode": normalized["mode"],
            "timeline_node": normalized["timeline_node"],
            "context_frames": normalized["context_frames"],
            "total_steps": len(normalized["steps"]),
            "request_key": eff_key,
            "request_digest": request_digest,
            "steps": normalized["steps"],
            "graph": normalized["graph"],
            "base_timeline": normalized["base_timeline"],
        }
        summary, created = await asyncio.to_thread(insert_batch, record)
        if not created:
            return summary, False

        self._emit_updated(summary, step_completed=False)
        self._wake.set()
        await self.tick()
        fresh = await asyncio.to_thread(get_batch, summary["id"], include_graph=False)
        return (fresh if fresh is not None else summary), True

    async def list_batches(
        self,
        *,
        sequence: str | None = None,
        include_finished: bool = False,
    ) -> dict[str, Any]:
        batches = await asyncio.to_thread(
            list_batches,
            sequence=sequence,
            include_finished=include_finished,
        )
        active_batch_id = next((b["id"] for b in batches if b["state"] in ACTIVE_STATES), None)
        result: dict[str, Any] = {
            "ok": True,
            "batches": batches,
            "active_batch_id": active_batch_id,
        }
        if sequence:
            all_active = await asyncio.to_thread(list_batches, include_finished=False)
            exclude_ids = {b["current_prompt_id"] for b in all_active if b.get("current_prompt_id")}
            result["sequence_prompts"] = active_sequence_prompts(
                self.instance,
                sequence,
                exclude_ids=exclude_ids,
            )
        return result

    async def get_batch(self, batch_id: str) -> dict[str, Any]:
        summary = await asyncio.to_thread(get_batch, batch_id, include_graph=False)
        if summary is None:
            raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
        return summary

    async def pause_batch(self, batch_id: str, *, immediate: bool = False) -> dict[str, Any]:
        async with self._lock:
            batch = await asyncio.to_thread(get_batch, batch_id, include_graph=False)
            if batch is None:
                raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
            state = batch["state"]
            if state == "paused":
                return batch
            if state in TERMINAL_STATES:
                raise BatchError(
                    "batch_not_active",
                    f"Batch {batch_id!r} cannot be paused from state {state!r}.",
                    status=409,
                )
            if state == "queued" and not batch.get("current_prompt_id"):
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "pause_requested": False,
                        "pause_reason": "user_paused",
                        "current_prompt_id": None,
                    },
                )
                self._clear_batch_runtime_state(batch_id)
                self._emit_updated(summary, step_completed=False)
                if int(batch.get("completed_steps") or 0) > 0:
                    full_batch = await self._load_full_batch(batch)
                    if full_batch is not None:
                        self._schedule_draft_video_build(full_batch)
                self._wake.set()
                return summary

            # state == "running"
            prompt_id = batch.get("current_prompt_id")
            if not prompt_id:
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "pause_requested": False,
                        "pause_reason": "user_paused",
                        "current_prompt_id": None,
                    },
                )
                self._clear_batch_runtime_state(batch_id)
                self._emit_updated(summary, step_completed=False)
                if int(batch.get("completed_steps") or 0) > 0:
                    full_batch = await self._load_full_batch(batch)
                    if full_batch is not None:
                        self._schedule_draft_video_build(full_batch)
                self._wake.set()
                return summary

            queue_state, _ = await asyncio.to_thread(self._inspect_prompt, prompt_id)
            if queue_state == "pending":
                self.instance.prompt_queue.delete_queue_item(
                    lambda row: isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id
                )
                after_state, _ = await asyncio.to_thread(self._inspect_prompt, prompt_id)
                if after_state == "missing":
                    steps = copy.deepcopy(batch["steps"])
                    idx = int(batch["current_index"])
                    if 0 <= idx < len(steps):
                        steps[idx]["state"] = "pending"
                        steps[idx]["prompt_id"] = None
                        steps[idx]["error"] = None
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "paused",
                            "pause_requested": False,
                            "pause_reason": "user_paused",
                            "current_prompt_id": None,
                            "steps": steps,
                        },
                    )
                    self._clear_batch_runtime_state(batch_id)
                    self._emit_updated(summary, step_completed=False)
                    if int(batch.get("completed_steps") or 0) > 0:
                        full_batch = await self._load_full_batch(batch)
                        if full_batch is not None:
                            self._schedule_draft_video_build(full_batch)
                    self._wake.set()
                    return summary

            summary = await asyncio.to_thread(update_batch, batch_id, {"pause_requested": True})
            if immediate:
                cancel_prompt(self.instance, prompt_id)
            self._emit_updated(summary, step_completed=False)
            self._wake.set()
            return summary

    async def resume_batch(self, batch_id: str, *, skip_failed: bool = False) -> dict[str, Any]:
        while True:
            draft_to_await: asyncio.Task | None = None
            async with self._lock:
                batch = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
                if batch is None:
                    raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
                if batch["state"] != "paused":
                    raise BatchError(
                        "batch_not_paused",
                        f"Batch {batch_id!r} cannot be resumed from state {batch['state']!r}.",
                        status=409,
                    )

                base_timeline = _decode_json(batch["base_timeline_json"], {})
                project_id = batch.get("project_id") or ""
                if project_id:
                    latest = await asyncio.to_thread(project_store.load_current, project_id)
                    if (
                        latest is not None
                        and (latest.get("sequence") or "") == batch["sequence"]
                        and isinstance(latest.get("timeline"), dict)
                    ):
                        base_timeline = copy.deepcopy(latest["timeline"])

                steps = copy.deepcopy(batch["steps"])
                idx = int(batch["current_index"])
                total = int(batch["total_steps"])

                if skip_failed:
                    step_failed = (
                        0 <= idx < len(steps)
                        and (
                            steps[idx].get("state") == "failed"
                            or batch.get("pause_reason") in ("step_failed", "step_interrupted")
                        )
                    )
                    if not step_failed:
                        raise BatchError(
                            "step_not_failed",
                            f"Batch {batch_id!r} has no failed or interrupted step to skip.",
                            status=409,
                        )
                    failed_step = steps[idx]
                    failed_kind = failed_step.get("resolved_kind") or failed_step.get("kind")
                    failed_id = failed_step.get("id")
                    remaining_slots = max(0, min(total, len(steps)) - (idx + 1))
                    if failed_kind == "box" and isinstance(failed_id, str) and failed_id and remaining_slots > 0:
                        graph = _decode_json(batch.get("graph_json"), {})
                        plan_for_skip: dict[str, Any] | None = None
                        if batch["mode"] == "unrendered":
                            plan_for_skip = await asyncio.to_thread(
                                self._request_batch_plan,
                                graph,
                                base_timeline,
                                batch["sequence"],
                                batch["timeline_node"],
                                int(batch["context_frames"]),
                                selected_outdated=[],
                            )
                            skipped_keys = {
                                (s.get("resolved_kind") or s.get("kind"), s.get("id"))
                                for s in steps[:idx]
                                if isinstance(s, dict) and s.get("state") == "skipped" and s.get("id") is not None
                            }
                            skipped_keys.add((failed_kind, failed_id))
                            raw_unrendered = [
                                s
                                for s in (plan_for_skip.get("steps") or [])
                                if isinstance(s, dict) and s.get("role") == "unrendered"
                            ]
                            candidates = [
                                item
                                for item in raw_unrendered
                                if (item.get("kind"), item.get("id")) not in skipped_keys
                            ][:remaining_slots]
                        else:
                            try:
                                plan_for_skip = await asyncio.to_thread(
                                    self._request_batch_plan,
                                    graph,
                                    base_timeline,
                                    batch["sequence"],
                                    batch["timeline_node"],
                                    int(batch["context_frames"]),
                                    selected_outdated=[],
                                )
                            except BatchError:
                                plan_for_skip = None
                            candidates = [
                                s
                                for s in steps[idx + 1 : min(total, len(steps))]
                                if isinstance(s, dict) and s.get("state") not in ("succeeded", "skipped")
                            ]
                        blocked = _find_dependent_steps(
                            {failed_id},
                            candidates,
                            base_timeline,
                            plan_for_skip,
                        )
                        if blocked:
                            names = ", ".join(item["label"] for item in blocked)
                            failed_label = str(failed_step.get("label") or f"Clip {failed_step.get('number') or failed_id}")
                            raise BatchError(
                                "skip_blocked_by_dependents",
                                f"Cannot skip {failed_label}: remaining steps depend on it ({names}).",
                                status=409,
                                details={
                                    "blocked_steps": blocked,
                                    "failed_step": {
                                        "kind": failed_kind,
                                        "id": failed_id,
                                        "label": failed_label,
                                    },
                                },
                            )

                    steps[idx]["state"] = "skipped"
                    steps[idx]["prompt_id"] = None
                    idx += 1
                    if idx >= total or idx >= len(steps):
                        summary = await asyncio.to_thread(
                            update_batch,
                            batch_id,
                            {
                                "state": "succeeded",
                                "current_index": idx,
                                "current_prompt_id": None,
                                "pause_requested": False,
                                "cancel_requested": False,
                                "pause_reason": "",
                                "error": None,
                                "steps": steps,
                            },
                            prune_terminal=True,
                        )
                        self._clear_batch_runtime_state(batch_id)
                        self._emit_updated(summary, step_completed=False)
                        self._schedule_draft_video_build(batch)
                        self._wake.set()
                        return summary
                elif 0 <= idx < len(steps) and steps[idx].get("state") in ("failed", "cancelled", "submitting"):
                    steps[idx]["state"] = "pending"
                    steps[idx]["prompt_id"] = None
                    steps[idx]["error"] = None

                if batch["mode"] == "steps":
                    if 0 <= idx < len(steps):
                        try:
                            prepare_batch_step(
                                base_timeline,
                                steps[idx],
                                context_frames=int(batch["context_frames"]),
                            )
                        except BatchError as err:
                            raise BatchError(
                                "step_unavailable",
                                str(err),
                                status=409,
                                details=err.details,
                            ) from err

                drafts_to_await = self._cancel_draft_tasks(str(batch.get("sequence") or "").strip())
                if not drafts_to_await:
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "queued",
                            "current_index": idx,
                            "pause_requested": False,
                            "cancel_requested": False,
                            "pause_reason": "",
                            "current_prompt_id": None,
                            "error": None,
                            "steps": steps,
                            "base_timeline_json": _encode_json(base_timeline),
                        },
                    )
                    self._clear_batch_runtime_state(batch_id)
                    self._emit_updated(summary, step_completed=False)
                    self._wake.set()
                    return summary
            await self._await_draft_tasks_shielded(drafts_to_await)

    async def cancel_batch(self, batch_id: str) -> dict[str, Any]:
        async with self._lock:
            batch = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
            if batch is None:
                raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
            if batch["state"] in TERMINAL_STATES:
                return await asyncio.to_thread(get_batch, batch_id, include_graph=False) or batch

            prompt_id = batch.get("current_prompt_id")
            if batch["state"] in ("running", "queued") and prompt_id:
                cancel_prompt(self.instance, prompt_id)
                after_state, _ = await asyncio.to_thread(self._inspect_prompt, prompt_id)
                if after_state != "missing":
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {"cancel_requested": True, "pause_requested": False},
                    )
                    self._emit_updated(summary, step_completed=False)
                    self._wake.set()
                    return summary

            steps = copy.deepcopy(batch["steps"])
            idx = int(batch["current_index"])
            if 0 <= idx < len(steps) and steps[idx].get("state") in ("pending", "submitting", "queued", "running"):
                steps[idx]["state"] = "cancelled"
            error_obj = {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx}
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "cancelled",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "",
                    "error": error_obj,
                    "steps": steps,
                },
                prune_terminal=True,
            )
            self._clear_batch_runtime_state(batch_id)
            self._emit_updated(summary, step_completed=False)
            self._schedule_draft_video_build(batch)
            self._wake.set()
            return summary

    async def _load_full_batch(self, batch: dict[str, Any]) -> dict[str, Any] | None:
        if "steps" in batch and "graph_json" in batch and "base_timeline_json" in batch:
            return batch
        return await asyncio.to_thread(get_batch, batch["id"], include_graph=True)

    async def tick(self) -> bool:
        """Advance the FIFO batch runner by one transition; returns True when state progressed."""
        progressed, _ = await self._tick_once()
        return progressed

    async def _tick_once(self) -> tuple[bool, bool]:
        """Run one runner tick; returns `(progressed, active)` where `active` means a batch is running/queued."""
        async with self._lock:
            active = await asyncio.to_thread(_get_active_batch_status)
            if active is None:
                return False, False

            if active["state"] == "running" or active.get("current_prompt_id"):
                progressed = await self._tick_running(active)
                return progressed, True

            batch_id = active["id"]
            if active["cancel_requested"]:
                nxt = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
                if nxt is None:
                    return False, False
                steps = copy.deepcopy(nxt["steps"])
                idx = int(nxt["current_index"])
                if 0 <= idx < len(steps) and steps[idx].get("state") in ("pending", "submitting", "queued", "running"):
                    steps[idx]["state"] = "cancelled"
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "cancelled",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "error": {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx},
                        "steps": steps,
                    },
                    prune_terminal=True,
                )
                self._clear_batch_runtime_state(batch_id)
                self._emit_updated(summary, step_completed=False)
                self._schedule_draft_video_build(nxt)
                return True, True
            if active["pause_requested"]:
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "pause_reason": "user_paused",
                    },
                )
                self._clear_batch_runtime_state(batch_id)
                self._emit_updated(summary, step_completed=False)
                completed_steps = int(summary.get("completed_steps") or 0)
                if completed_steps > 0:
                    full_batch = await self._load_full_batch(active)
                    if full_batch is not None:
                        self._schedule_draft_video_build(full_batch, completed_steps=completed_steps)
                return True, True

            nxt = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
            if nxt is None:
                return False, False
            progressed = await self._submit_current_step(nxt)
            return progressed, True

    async def _tick_running(self, batch: dict[str, Any]) -> bool:
        batch_id = batch["id"]
        prompt_id = batch.get("current_prompt_id")
        if not prompt_id:
            full_batch = await self._load_full_batch(batch)
            if full_batch is None:
                return False
            return await self._submit_current_step(full_batch)

        status, entry = await asyncio.to_thread(self._inspect_prompt, prompt_id)
        idx = int(batch["current_index"])
        mutation_key = (batch_id, idx, prompt_id)

        if status in ("running", "pending"):
            self._missing_strikes.pop(batch_id, None)
            if batch["cancel_requested"]:
                cancel_prompt(self.instance, prompt_id)
                after_state, _ = await asyncio.to_thread(self._inspect_prompt, prompt_id)
                if after_state == "missing":
                    full_batch = await self._load_full_batch(batch)
                    if full_batch is None:
                        return False
                    steps = copy.deepcopy(full_batch["steps"])
                    if 0 <= idx < len(steps):
                        steps[idx]["state"] = "cancelled"
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "cancelled",
                            "current_prompt_id": None,
                            "pause_requested": False,
                            "cancel_requested": False,
                            "pause_reason": "",
                            "error": {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx},
                            "steps": steps,
                        },
                        prune_terminal=True,
                    )
                    self._clear_batch_runtime_state(batch_id)
                    self._emit_updated(summary, step_completed=False)
                    self._schedule_draft_video_build(full_batch)
                    return True
                return False

            if batch["pause_requested"] and status == "pending":
                self.instance.prompt_queue.delete_queue_item(
                    lambda row: isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id
                )
                after_state, _ = await asyncio.to_thread(self._inspect_prompt, prompt_id)
                if after_state == "missing":
                    full_batch = await self._load_full_batch(batch)
                    if full_batch is None:
                        return False
                    steps = copy.deepcopy(full_batch["steps"])
                    if 0 <= idx < len(steps):
                        steps[idx]["state"] = "pending"
                        steps[idx]["prompt_id"] = None
                        steps[idx]["error"] = None
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "paused",
                            "current_prompt_id": None,
                            "pause_requested": False,
                            "pause_reason": "user_paused",
                            "steps": steps,
                        },
                    )
                    self._clear_batch_runtime_state(batch_id)
                    self._emit_updated(summary, step_completed=False)
                    self._schedule_draft_video_build(full_batch)
                    return True
                return False

            has_uncommitted = mutation_key in self._uncommitted_step_mutations
            if status == "pending" and (
                self._queued_step_marked.get(batch_id) != (idx, prompt_id)
                or batch.get("state") != "running"
                or has_uncommitted
            ):
                full_batch = await self._load_full_batch(batch)
                if full_batch is not None:
                    steps = full_batch["steps"]
                    step_is_submitting = 0 <= idx < len(steps) and steps[idx].get("state") == "submitting"
                    needs_state_update = step_is_submitting or full_batch.get("state") != "running"
                    stashed = self._uncommitted_step_mutations.get(mutation_key)
                    if needs_state_update or stashed is not None:
                        updates: dict[str, Any] = {"state": "running"}
                        if step_is_submitting:
                            steps = copy.deepcopy(steps)
                            steps[idx]["state"] = "queued"
                            updates["steps"] = steps
                        if stashed is not None:
                            updates["base_timeline_json"] = _encode_json(stashed[0])
                        summary = await asyncio.to_thread(update_batch, batch_id, updates)
                        if stashed is not None:
                            self._uncommitted_step_mutations.pop(mutation_key, None)
                            await self._write_back_step_mutation(full_batch, stashed[1])
                        self._emit_updated(summary, step_completed=False)
                    self._queued_step_marked[batch_id] = (idx, prompt_id)
                    self._submit_errors.pop(mutation_key, None)

            if status == "running" and (
                self._running_step_marked.get(batch_id) != (idx, prompt_id)
                or batch.get("state") != "running"
                or has_uncommitted
            ):
                full_batch = await self._load_full_batch(batch)
                if full_batch is not None:
                    steps = full_batch["steps"]
                    step_not_running = 0 <= idx < len(steps) and steps[idx].get("state") != "running"
                    needs_state_update = step_not_running or full_batch.get("state") != "running"
                    stashed = self._uncommitted_step_mutations.get(mutation_key)
                    if needs_state_update or stashed is not None:
                        updates = {"state": "running"}
                        if step_not_running:
                            steps = copy.deepcopy(steps)
                            steps[idx]["state"] = "running"
                            updates["steps"] = steps
                        if stashed is not None:
                            updates["base_timeline_json"] = _encode_json(stashed[0])
                        summary = await asyncio.to_thread(update_batch, batch_id, updates)
                        if stashed is not None:
                            self._uncommitted_step_mutations.pop(mutation_key, None)
                            await self._write_back_step_mutation(full_batch, stashed[1])
                        self._emit_updated(summary, step_completed=False)
                    self._running_step_marked[batch_id] = (idx, prompt_id)
                    self._queued_step_marked[batch_id] = (idx, prompt_id)
                    self._submit_errors.pop(mutation_key, None)
            return False

        if status == "history":
            self._missing_strikes.pop(batch_id, None)
            status_info = (entry or {}).get("status") or {}
            messages = status_info.get("messages") or []
            exec_error = next(
                (m for m in messages if isinstance(m, (list, tuple)) and m and m[0] == "execution_error"),
                None,
            )
            exec_interrupted = next(
                (m for m in messages if isinstance(m, (list, tuple)) and m and m[0] == "execution_interrupted"),
                None,
            )

            if exec_error is not None or status_info.get("status_str") == "error":
                full_batch = await self._load_full_batch(batch)
                if full_batch is None:
                    return False
                steps = copy.deepcopy(full_batch["steps"])
                self._clear_batch_runtime_state(batch_id)
                # Keep execution_interrupted distinct from execution_error when status_str is "error".
                if exec_error is None and exec_interrupted is not None:
                    return await self._handle_interrupted(full_batch, steps, idx)
                error_obj = _extract_execution_error(exec_error, status_info, step_index=idx)
                if 0 <= idx < len(steps):
                    steps[idx]["state"] = "failed"
                    steps[idx]["error"] = error_obj
                if full_batch["cancel_requested"]:
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "cancelled",
                            "current_prompt_id": None,
                            "pause_requested": False,
                            "cancel_requested": False,
                            "pause_reason": "",
                            "error": {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx},
                            "steps": steps,
                        },
                        prune_terminal=True,
                    )
                    self._emit_updated(summary, step_completed=False)
                    self._schedule_draft_video_build(full_batch)
                    return True
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "step_failed",
                        "error": error_obj,
                        "steps": steps,
                    },
                )
                self._emit_updated(summary, step_completed=False)
                self._schedule_draft_video_build(full_batch)
                return True

            if exec_interrupted is not None:
                full_batch = await self._load_full_batch(batch)
                if full_batch is None:
                    return False
                steps = copy.deepcopy(full_batch["steps"])
                self._clear_batch_runtime_state(batch_id)
                return await self._handle_interrupted(full_batch, steps, idx)

            if status_info.get("status_str") == "success" and status_info.get("completed") is True:
                full_batch = await self._load_full_batch(batch)
                if full_batch is None:
                    return False
                steps = copy.deepcopy(full_batch["steps"])
                stashed = self._uncommitted_step_mutations.get(mutation_key)
                if stashed is not None:
                    stashed_timeline_json = _encode_json(stashed[0])
                    full_batch["base_timeline_json"] = stashed_timeline_json
                else:
                    stashed_timeline_json = None
                if 0 <= idx < len(steps):
                    steps[idx]["state"] = "succeeded"
                    steps[idx]["error"] = None
                completed_steps = int(full_batch["completed_steps"]) + 1
                next_index = idx + 1

                if full_batch["cancel_requested"]:
                    cancel_updates: dict[str, Any] = {
                        "state": "cancelled",
                        "completed_steps": completed_steps,
                        "current_index": next_index,
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "error": {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx},
                        "steps": steps,
                    }
                    if stashed_timeline_json is not None:
                        cancel_updates["base_timeline_json"] = stashed_timeline_json
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        cancel_updates,
                        prune_terminal=True,
                    )
                    self._clear_batch_runtime_state(batch_id)
                    if stashed is not None:
                        await self._write_back_step_mutation(full_batch, stashed[1])
                    self._emit_updated(summary, step_completed=True)
                    self._schedule_draft_video_build(full_batch, completed_steps=completed_steps)
                    return True

                if next_index >= int(full_batch["total_steps"]):
                    done_updates: dict[str, Any] = {
                        "state": "succeeded",
                        "completed_steps": completed_steps,
                        "current_index": next_index,
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "steps": steps,
                    }
                    if stashed_timeline_json is not None:
                        done_updates["base_timeline_json"] = stashed_timeline_json
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        done_updates,
                        prune_terminal=True,
                    )
                    self._clear_batch_runtime_state(batch_id)
                    if stashed is not None:
                        await self._write_back_step_mutation(full_batch, stashed[1])
                    self._emit_updated(summary, step_completed=True)
                    return True

                if full_batch["pause_requested"]:
                    pause_updates: dict[str, Any] = {
                        "state": "paused",
                        "completed_steps": completed_steps,
                        "current_index": next_index,
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "user_paused",
                        "steps": steps,
                    }
                    if stashed_timeline_json is not None:
                        pause_updates["base_timeline_json"] = stashed_timeline_json
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        pause_updates,
                    )
                    self._clear_batch_runtime_state(batch_id)
                    if stashed is not None:
                        await self._write_back_step_mutation(full_batch, stashed[1])
                    self._emit_updated(summary, step_completed=True)
                    self._schedule_draft_video_build(full_batch, completed_steps=completed_steps)
                    return True

                advance_updates: dict[str, Any] = {
                    "state": "running",
                    "completed_steps": completed_steps,
                    "current_index": next_index,
                    "current_prompt_id": None,
                    "steps": steps,
                }
                if stashed_timeline_json is not None:
                    advance_updates["base_timeline_json"] = stashed_timeline_json
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    advance_updates,
                )
                self._clear_batch_runtime_state(batch_id)
                if stashed is not None:
                    await self._write_back_step_mutation(full_batch, stashed[1])
                self._emit_updated(summary, step_completed=True)
                updated_row = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
                if updated_row is not None:
                    await self._submit_current_step(updated_row)
                return True

            if batch["cancel_requested"]:
                full_batch = await self._load_full_batch(batch)
                if full_batch is None:
                    return False
                steps = copy.deepcopy(full_batch["steps"])
                if 0 <= idx < len(steps) and steps[idx].get("state") in ("pending", "submitting", "queued", "running"):
                    steps[idx]["state"] = "cancelled"
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "cancelled",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "error": {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx},
                        "steps": steps,
                    },
                    prune_terminal=True,
                )
                self._clear_batch_runtime_state(batch_id)
                self._emit_updated(summary, step_completed=False)
                self._schedule_draft_video_build(full_batch)
                return True

            return False

        # status == "missing"
        strikes = self._missing_strikes.get(batch_id, 0) + 1
        self._missing_strikes[batch_id] = strikes
        if strikes < _MISSING_STRIKE_LIMIT:
            return False

        submit_error = self._submit_errors.pop(mutation_key, None)
        self._clear_batch_runtime_state(batch_id)
        full_batch = await self._load_full_batch(batch)
        if full_batch is None:
            return False
        steps = copy.deepcopy(full_batch["steps"])
        if full_batch["pause_requested"] and not full_batch["cancel_requested"]:
            if 0 <= idx < len(steps):
                steps[idx]["state"] = "pending"
                steps[idx]["prompt_id"] = None
                steps[idx]["error"] = None
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "paused",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "pause_reason": "user_paused",
                    "steps": steps,
                },
            )
            self._emit_updated(summary, step_completed=False)
            self._schedule_draft_video_build(full_batch)
            return True

        if full_batch["cancel_requested"]:
            error_obj = {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx}
            if 0 <= idx < len(steps):
                steps[idx]["state"] = "cancelled"
                steps[idx]["error"] = error_obj
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "cancelled",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "",
                    "error": error_obj,
                    "steps": steps,
                },
                prune_terminal=True,
            )
            self._emit_updated(summary, step_completed=False)
            self._schedule_draft_video_build(full_batch)
            return True

        if submit_error:
            error_obj = {
                "code": "removed_from_queue",
                "message": f"Stopped: failed to enqueue prompt ({submit_error}).",
                "step_index": idx,
                "submit_error": submit_error,
            }
        else:
            error_obj = {
                "code": "removed_from_queue",
                "message": "Stopped: the queued run was removed from ComfyUI's queue.",
                "step_index": idx,
            }
        if 0 <= idx < len(steps):
            steps[idx]["state"] = "failed"
            steps[idx]["prompt_id"] = None
            steps[idx]["error"] = error_obj
        summary = await asyncio.to_thread(
            update_batch,
            batch_id,
            {
                "state": "paused",
                "current_prompt_id": None,
                "pause_requested": False,
                "cancel_requested": False,
                "pause_reason": "step_interrupted",
                "error": error_obj,
                "steps": steps,
            },
        )
        self._emit_updated(summary, step_completed=False)
        self._schedule_draft_video_build(full_batch)
        return True

    async def _handle_interrupted(
        self,
        batch: dict[str, Any],
        steps: list[dict[str, Any]],
        idx: int,
    ) -> bool:
        batch_id = batch["id"]
        if batch["pause_requested"] and not batch["cancel_requested"]:
            if 0 <= idx < len(steps):
                steps[idx]["state"] = "pending"
                steps[idx]["prompt_id"] = None
                steps[idx]["error"] = None
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "paused",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "user_paused",
                    "steps": steps,
                },
            )
            self._emit_updated(summary, step_completed=False)
            self._schedule_draft_video_build(batch)
            return True

        if batch["cancel_requested"]:
            error_obj = {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx}
            if 0 <= idx < len(steps):
                steps[idx]["state"] = "cancelled"
                steps[idx]["error"] = error_obj
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "cancelled",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "",
                    "error": error_obj,
                    "steps": steps,
                },
                prune_terminal=True,
            )
            self._emit_updated(summary, step_completed=False)
            self._schedule_draft_video_build(batch)
            return True

        error_obj = {
            "code": "interrupted",
            "message": "Stopped: the running prompt was interrupted.",
            "step_index": idx,
        }
        if 0 <= idx < len(steps):
            steps[idx]["state"] = "failed"
            steps[idx]["prompt_id"] = None
            steps[idx]["error"] = error_obj
        summary = await asyncio.to_thread(
            update_batch,
            batch_id,
            {
                "state": "paused",
                "current_prompt_id": None,
                "pause_requested": False,
                "cancel_requested": False,
                "pause_reason": "step_interrupted",
                "error": error_obj,
                "steps": steps,
            },
        )
        self._emit_updated(summary, step_completed=False)
        self._schedule_draft_video_build(batch)
        return True

    async def _submit_current_step(self, batch: dict[str, Any]) -> bool:
        batch_id = batch["id"]
        graph = _decode_json(batch.get("graph_json"), {})
        base_timeline = _decode_json(batch.get("base_timeline_json"), {})
        steps = copy.deepcopy(batch["steps"])
        idx = int(batch["current_index"])
        total = int(batch["total_steps"])
        context_frames = int(batch["context_frames"])

        if idx >= total or idx >= len(steps):
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "succeeded",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "",
                    "steps": steps,
                },
                prune_terminal=True,
            )
            self._emit_updated(summary, step_completed=False)
            return True

        step = copy.deepcopy(steps[idx])
        intent_committed = False
        enqueue_completed = False
        intent_summary: dict[str, Any] | None = None
        validated: dict[str, Any] | None = None
        try:
            if batch["mode"] == "unrendered" or step.get("kind") == "next":
                plan, remaining = await asyncio.to_thread(
                    self._resolve_unrendered_plan,
                    graph,
                    base_timeline,
                    batch["sequence"],
                    batch["timeline_node"],
                    context_frames,
                )
                skipped_keys = {
                    (s.get("resolved_kind") or s.get("kind"), s.get("id"))
                    for s in steps[:idx]
                    if isinstance(s, dict) and s.get("state") == "skipped" and s.get("id") is not None
                }
                skipped_box_ids = {
                    s.get("id")
                    for s in steps[:idx]
                    if isinstance(s, dict)
                    and s.get("state") == "skipped"
                    and (s.get("resolved_kind") or s.get("kind")) == "box"
                    and isinstance(s.get("id"), str)
                    and s.get("id")
                }
                if skipped_keys:
                    remaining = [
                        item for item in remaining
                        if (item.get("kind"), item.get("id")) not in skipped_keys
                    ]
                if not remaining:
                    for j in range(idx, len(steps)):
                        if steps[j].get("state") in ("pending", "submitting", "queued", "running"):
                            steps[j]["state"] = "skipped"
                            steps[j]["prompt_id"] = None
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "succeeded",
                            "current_prompt_id": None,
                            "pause_requested": False,
                            "cancel_requested": False,
                            "pause_reason": "",
                            "steps": steps,
                        },
                        prune_terminal=True,
                    )
                    self._clear_batch_runtime_state(batch_id)
                    self._emit_updated(summary, step_completed=False)
                    self._schedule_draft_video_build(batch)
                    return True

                if skipped_box_ids:
                    blocked_next = _find_dependent_steps(
                        skipped_box_ids,
                        [remaining[0]],
                        base_timeline,
                        plan,
                    )
                    if blocked_next:
                        blocked_item = blocked_next[0]
                        raise BatchError(
                            "skipped_dependency_blocked",
                            f"Cannot render {blocked_item['label']}: depends on a previously skipped clip ({blocked_item['reason']}).",
                            status=409,
                            details={
                                "blocked_steps": blocked_next,
                                "skipped_box_ids": sorted(skipped_box_ids),
                            },
                        )

                remaining_slots = max(0, total - idx)
                window = remaining[:remaining_slots]
                next_item = _unrendered_step_for_prepare(
                    remaining[0],
                    window,
                    base_timeline,
                    plan.get("box_meta") if isinstance(plan, dict) else None,
                )
                defer_flag = len(remaining) > 1 and idx < total - 1
                prepared = prepare_batch_step(
                    base_timeline,
                    next_item,
                    context_frames=context_frames,
                    defer_full_video=defer_flag,
                    keep_seeds=bool(step.get("keep_seed", False)),
                )
                step["label"] = prepared["display_label"]
                step["resolved_kind"] = next_item.get("kind")
                step["id"] = next_item.get("id")
                step["number"] = next_item.get("number")
                step["box_id"] = next_item.get("box_id")
                step["box_number"] = next_item.get("box_number")
                step["unfreeze_ending"] = bool(next_item.get("unfreeze_ending", False))
                step["defer_full_video"] = defer_flag
            else:
                prepared = prepare_batch_step(
                    base_timeline,
                    step,
                    context_frames=context_frames,
                )
                step["label"] = prepared["display_label"]

            validated = await self._validate_step_prompt(
                batch_id=batch_id,
                sequence=batch["sequence"],
                step_index=idx,
                graph=graph,
                timeline_node=batch["timeline_node"],
                prepared=prepared,
            )

            # Persist durable write-ahead intent BEFORE mutating queue state or enqueueing.
            # Keep batch state unchanged until prompt_queue.put succeeds so external observers
            # never see state="running" before the prompt is actually queued.
            step["state"] = "submitting"
            step["prompt_id"] = validated["prompt_id"]
            step["error"] = None
            steps[idx] = step
            intent_summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "current_prompt_id": validated["prompt_id"],
                    "steps": steps,
                },
            )
            intent_committed = True
            self._clear_batch_runtime_state(batch_id)

            number = getattr(self.instance, "number", 0)
            self.instance.number = number + 1
            story_vram.enqueue_release_gate_if_needed(
                self.instance,
                validated["prompt_id"],
                validated["prompt"],
                outputs_to_execute=validated["outputs_to_execute"],
                assigned_number=number,
            )
            validated["extra_data"]["create_time"] = int(time.time() * 1000)
            self.instance.prompt_queue.put(
                (
                    number,
                    validated["prompt_id"],
                    validated["prompt"],
                    validated["extra_data"],
                    validated["outputs_to_execute"],
                    validated["sensitive"],
                )
            )
            enqueue_completed = True

            # Stash uncommitted timeline mutation before post-enqueue SQLite write so
            # _tick_running can recover it if update_batch fails under lock contention.
            prompt_id = validated["prompt_id"]
            mutation_key = (batch_id, idx, prompt_id)
            if prepared["changed"]:
                self._uncommitted_step_mutations[mutation_key] = (
                    prepared["timeline"],
                    prepared["mutation"],
                )

            # Commit queued step state and mutated timeline only AFTER validation and enqueue succeeded.
            step["state"] = "queued"
            step["prompt_id"] = prompt_id
            step["error"] = None
            steps[idx] = step
            updates: dict[str, Any] = {
                "state": "running",
                "current_prompt_id": prompt_id,
                "steps": steps,
            }
            if prepared["changed"]:
                updates["base_timeline_json"] = _encode_json(prepared["timeline"])
            summary = await asyncio.to_thread(update_batch, batch_id, updates)
            self._uncommitted_step_mutations.pop(mutation_key, None)
            self._queued_step_marked[batch_id] = (idx, prompt_id)
            self._submit_errors.pop(mutation_key, None)

            if prepared["changed"] and prepared["mutation"] and batch.get("project_id"):
                await self._write_back_step_mutation(batch, prepared["mutation"])

            self._emit_updated(summary, step_completed=False)
            return True
        except Exception as err:
            if intent_committed:
                if not enqueue_completed and validated is not None:
                    err_text = str(err).strip()
                    err_detail = f"{type(err).__name__}: {err_text}" if err_text else type(err).__name__
                    self._submit_errors[(batch_id, idx, validated["prompt_id"])] = err_detail
                logger.exception(
                    "studio_batches: post-intent submission error for batch %s step %d (prompt %s); deferring to reconciliation",
                    batch_id,
                    idx,
                    validated["prompt_id"] if validated else None,
                )
                if intent_summary is not None:
                    self._emit_updated(intent_summary, step_completed=False)
                return False
            if isinstance(err, BatchError) and isinstance(err.details, dict) and isinstance(err.details.get("diagnostics"), dict):
                error_obj = {**err.details["diagnostics"], "step_index": idx}
            elif isinstance(err, BatchError):
                error_obj = {"code": err.code, "message": str(err), "step_index": idx}
                if isinstance(err.details, dict):
                    for detail_key in ("blockers", "blocked_steps", "skipped_box_ids"):
                        if detail_key in err.details:
                            error_obj[detail_key] = err.details[detail_key]
            else:
                error_obj = {"code": "submit_failed", "message": str(err), "step_index": idx}
            step["state"] = "failed"
            step["prompt_id"] = None
            step["error"] = error_obj
            steps[idx] = step
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "paused",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "step_failed",
                    "error": error_obj,
                    "steps": steps,
                },
            )
            self._clear_batch_runtime_state(batch_id)
            self._emit_updated(summary, step_completed=False)
            self._schedule_draft_video_build(batch)
            return True


def _active_runner(instance=None) -> StudioBatchRunner | None:
    """Return the active StudioBatchRunner attached to `PromptServer.instance`, or None if unavailable."""
    if instance is None:
        server_mod = sys.modules.get("server")
        prompt_server = getattr(server_mod, "PromptServer", None) if server_mod is not None else None
        instance = getattr(prompt_server, "instance", None) if prompt_server is not None else None
    if instance is None:
        return None
    runner = getattr(instance, "_h3c_studio_batches", None)
    return runner if isinstance(runner, StudioBatchRunner) else None


def get_runner(instance=None) -> StudioBatchRunner:
    """Return the singleton StudioBatchRunner attached to `PromptServer.instance`."""
    if instance is None:
        server_mod = sys.modules.get("server")
        prompt_server = getattr(server_mod, "PromptServer", None) if server_mod is not None else None
        instance = getattr(prompt_server, "instance", None) if prompt_server is not None else None
        if instance is None:
            from server import PromptServer

            instance = getattr(PromptServer, "instance", None)
    if instance is None:
        raise RuntimeError("PromptServer instance is not available.")
    runner = getattr(instance, "_h3c_studio_batches", None)
    if runner is None:
        runner = StudioBatchRunner(instance)
        instance._h3c_studio_batches = runner
    return runner
