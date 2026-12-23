"""SQLite persistence, lazy step preparation, and targeted write-back for server-side Studio batches."""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import secrets
import time
import uuid
from typing import Any, Callable

from . import nodes as continuity
from . import project_store, store, studio_db, timeline as rules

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


def public_summary(row: dict[str, Any], *, include_steps: bool = False) -> dict[str, Any]:
    """Build a public batch summary dict; never includes graph_json or base_timeline_json."""
    steps = _decode_json(row.get("steps_json"), [])
    if not isinstance(steps, list):
        steps = []
    current_index = int(row.get("current_index") or 0)
    current_label = ""
    if 0 <= current_index < len(steps) and isinstance(steps[current_index], dict):
        current_label = str(steps[current_index].get("label") or "")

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
        "context_frames": int(row.get("context_frames") or 39),
        "total_steps": int(row.get("total_steps") or 0),
        "current_index": current_index,
        "completed_steps": int(row.get("completed_steps") or 0),
        "current_prompt_id": row.get("current_prompt_id"),
        "current_label": current_label,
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
    if isinstance(freeze, dict) and _is_int(freeze.get("frames")):
        rendered = freeze["frames"]
    else:
        raw_frames = box.get("frames")
        rendered = int(raw_frames) if _is_finite_number(raw_frames) else 0
    trim_in = box.get("trim_in")
    t_in = trim_in if _is_int(trim_in) and trim_in > 0 else 0
    trim_out = box.get("trim_out")
    t_out = min(rendered, trim_out) if _is_int(trim_out) else rendered
    return max(0, t_out - t_in)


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
            if copied.get("guide_frame") is not None:
                gf = copied["guide_frame"] - t_in
                if in_f <= gf < out_f:
                    copied["guide_frame"] = gf
                else:
                    copied.pop("guide_frame", None)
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
    visible = max(1, t_out - t_in)
    fresh = _is_fresh(state, index)
    most = _max_frames(state)
    was_imported = box.get("imported") is True
    was_trimmed = t_in > 0 or t_out < rendered or bool(box.get("freeze"))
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
    for key in ("trim_in", "trim_out", "source_take", "source_box", "freeze", "imported", "import_name"):
        box.pop(key, None)
    if was_trimmed or next_frames != rendered:
        _rebase_after_length_change(box, t_in, next_frames, fresh)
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

        if _has_renderable_clip_edits(state, idx):
            _commit_clip_edits_for_render(state, idx, context_frames)
            changed = True
            set_fields["frames"] = box["frames"]
            if "exact" in box:
                set_fields["exact"] = box["exact"]
            else:
                delete_fields.append("exact")
            for key in ("trim_in", "trim_out", "source_take", "source_box", "freeze", "imported", "import_name"):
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

        if box.get("seed_mode") == "randomize" or box.get("seed") is None:
            box["seed"] = _roll_distinct_seed(box.get("seed"), seed_fn)
            set_fields["seed"] = box["seed"]
            changed = True

        request: dict[str, Any] = {"render_box": idx + 1}
        if step.get("unfreeze_ending"):
            request["unfreeze_ending"] = True
        if effective_defer:
            request["defer_full_video"] = True

        mutation = (
            {"kind": "box", "box_id": box["id"], "set": set_fields, "delete": delete_fields}
            if changed
            else None
        )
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
        if seed_mode == "randomize" or layer.get("seed") is None:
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
    if not set_fields and not delete_fields:
        return False

    kind = mutation.get("kind")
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
