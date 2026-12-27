"""Project store submodule: crud."""

import copy
import json
import os
from .. import prompt_spec
from .. import store
from .. import studio_db
import time
from .paths import (
    LOCK,
    _canonical_json,
    _compute_disk_sig,
    _encode_json,
    _normalize_timeline,
    _normalize_title,
    _project_metrics,
    _row_to_current_dict,
    _validate_id,
    _validate_sequence,
)
from .index import (
    _notify_project_updated,
    _sync_take_refs_in_tx,
    _upsert_meta_and_fts_in_tx,
)

def _validate_save_current_payload(
    project_id,
    *,
    title,
    sequence,
    timeline,
    story_settings=None,
    expected_revision=None,
    folder: str | None = None,
) -> tuple[str, str, str | None, dict | None, str | None]:
    """Validate and normalize save_current inputs without touching SQLite or disk."""
    pid = _validate_id(project_id, "project_id")
    seq = _validate_sequence(sequence)
    provided_title = _normalize_title(title) if title is not None else None
    provided_tl = _normalize_timeline(timeline) if timeline is not None else None
    if isinstance(provided_tl, dict):
        prompt_spec.sync_timeline_prompts(provided_tl)
    if story_settings is not None and not isinstance(story_settings, dict):
        raise ValueError("story_settings must be a JSON object.")
    if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
        raise ValueError("expected_revision must be a non-negative integer.")
    norm_folder = studio_db._validate_mandatory_folder(folder) if folder is not None else None
    return pid, seq, provided_title, provided_tl, norm_folder


def save_current(
    project_id,
    *,
    title,
    sequence,
    timeline,
    story_settings=None,
    expected_revision=None,
    client_id: str = "",
    folder: str | None = None,
    _notify: bool = True,
) -> dict:
    """Atomically upsert a project in studio.sqlite3; returns {id, revision, updated, disk_sig, conflict?}."""
    pid, seq, provided_title, provided_tl, norm_folder = _validate_save_current_payload(
        project_id,
        title=title,
        sequence=sequence,
        timeline=timeline,
        story_settings=story_settings,
        expected_revision=expected_revision,
        folder=folder,
    )
    clean_client_id = str(client_id or "")

    with LOCK:
        with studio_db.transaction() as db:
            row = db.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
            existing = _row_to_current_dict(row) if (row is not None and int(row["revision"]) > 0) else None
            current_rev = existing["revision"] if existing is not None else 0
            existing_sig = existing["disk_sig"] if existing is not None else ""

            if expected_revision is not None and current_rev != expected_revision:
                existing_folder_matches = True
                if existing is not None and norm_folder is not None:
                    meta_row = db.execute(
                        "SELECT folder FROM library_meta WHERE project_key = ?", (pid,)
                    ).fetchone()
                    existing_folder = (
                        (meta_row["folder"] or "").strip() if meta_row is not None else ""
                    ) or studio_db.DEFAULT_FOLDER
                    existing_folder_matches = existing_folder == norm_folder
                if (
                    existing is not None
                    and existing_folder_matches
                    and seq == existing["sequence"]
                    and (provided_title is None or provided_title == existing["title"])
                    and (provided_tl is None or _canonical_json(provided_tl) == _canonical_json(existing["timeline"]))
                    and (
                        story_settings is None
                        or _canonical_json(story_settings) == _canonical_json(existing.get("story_settings") or {})
                    )
                ):
                    return {
                        "id": pid,
                        "revision": current_rev,
                        "updated": existing["updated"],
                        "disk_sig": existing_sig,
                        "deduped": True,
                    }
                return {
                    "id": pid,
                    "revision": current_rev,
                    "updated": existing["updated"] if existing is not None else 0,
                    "disk_sig": existing_sig,
                    "conflict": True,
                    "project": existing,
                }

            old_title = existing["title"] if existing is not None else None
            old_story_title = (
                ((existing.get("timeline") or {}).get("story") or {}).get("title")
                if existing is not None and isinstance(existing.get("timeline"), dict)
                else None
            )
            tl = provided_tl if provided_tl is not None else copy.deepcopy((existing or {}).get("timeline") or {})
            new_story_title = (
                (tl.get("story") or {}).get("title")
                if isinstance(tl, dict) and isinstance(tl.get("story"), dict)
                else None
            )

            clear_custom_title = False
            if provided_title is not None:
                clean_title = provided_title
                if old_title is not None and clean_title != old_title:
                    clear_custom_title = True
            else:
                if (
                    isinstance(new_story_title, str)
                    and new_story_title.strip()
                    and new_story_title.strip() != (str(old_story_title or "").strip())
                ):
                    clean_title = _normalize_title(new_story_title)
                    clear_custom_title = True
                else:
                    clean_title = old_title or "Untitled project"

            settings = (
                copy.deepcopy(story_settings)
                if story_settings is not None
                else copy.deepcopy((existing or {}).get("story_settings") or {})
            )
            checkpoint_name = str(settings.get("legacy_checkpoint_name") or "")
            revision = current_rev + 1
            updated = time.time()
            created = float(row["created"]) if (row is not None and row["created"]) else updated
            workflow_snapshot_json = row["workflow_snapshot_json"] if row is not None else None

            tl_json = _encode_json(tl)
            ss_json = _encode_json(settings)
            box_count, duration_s = _project_metrics(tl)
            disk_sig = _compute_disk_sig(pid, clean_title, seq, revision, tl_json, ss_json)

            db.execute(
                """
                INSERT INTO projects
                    (id, title, sequence, revision, disk_sig, box_count, duration_s, checkpoint_name,
                     timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    sequence = excluded.sequence,
                    revision = excluded.revision,
                    disk_sig = excluded.disk_sig,
                    box_count = excluded.box_count,
                    duration_s = excluded.duration_s,
                    checkpoint_name = excluded.checkpoint_name,
                    timeline_json = excluded.timeline_json,
                    story_settings_json = excluded.story_settings_json,
                    workflow_snapshot_json = excluded.workflow_snapshot_json,
                    updated = excluded.updated
                """,
                (
                    pid,
                    clean_title,
                    seq,
                    revision,
                    disk_sig,
                    box_count,
                    duration_s,
                    checkpoint_name,
                    tl_json,
                    ss_json,
                    workflow_snapshot_json,
                    created,
                    updated,
                ),
            )
            _sync_take_refs_in_tx(
                db,
                owner_kind="project",
                owner_id=pid,
                sequence=seq,
                timeline=tl,
            )
            _upsert_meta_and_fts_in_tx(
                db,
                project_id=pid,
                title=clean_title,
                sequence=seq,
                timeline=tl,
                story_settings=settings,
                updated=updated,
                created=created,
                clear_custom_title=clear_custom_title,
                folder=norm_folder,
            )

    if _notify:
        _notify_project_updated(
            pid,
            revision=revision,
            sequence=seq,
            title=clean_title,
            client_id=clean_client_id,
        )
    return {"id": pid, "revision": revision, "updated": updated, "disk_sig": disk_sig}


def load_current(project_id) -> dict | None:
    """Load saved project from studio.sqlite3 with disk_sig, or None if not found."""
    pid = _validate_id(project_id, "project_id")
    with LOCK, studio_db.connect() as db:
        row = db.execute(
            "SELECT * FROM projects WHERE id = ? AND revision > 0", (pid,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_current_dict(row)


def load_current_meta(project_id) -> dict | None:
    """Load lightweight metadata + disk_sig for a project, or None."""
    pid = _validate_id(project_id, "project_id")
    with LOCK, studio_db.connect() as db:
        row = db.execute(
            """
            SELECT id, title, sequence, revision, timeline_json, story_settings_json, updated
            FROM projects WHERE id = ? AND revision > 0
            """,
            (pid,),
        ).fetchone()
        if row is None:
            return None
        sig = _compute_disk_sig(
            row["id"],
            row["title"],
            row["sequence"],
            int(row["revision"]),
            row["timeline_json"] or "{}",
            row["story_settings_json"] or "{}",
        )
        return {
            "ok": True,
            "project_id": row["id"],
            "revision": int(row["revision"]),
            "sequence": row["sequence"] or "",
            "updated": float(row["updated"]),
            "disk_sig": sig,
        }


def load_workflow_snapshot(project_id) -> dict | None:
    """Load persisted workflow snapshot for `project_id`, or None if absent."""
    pid = _validate_id(project_id, "project_id")
    with LOCK, studio_db.connect() as db:
        row = db.execute(
            "SELECT workflow_snapshot_json FROM projects WHERE id = ?", (pid,)
        ).fetchone()
        if row is None or not row["workflow_snapshot_json"]:
            return None
        try:
            data = json.loads(row["workflow_snapshot_json"])
        except ValueError:
            return None
        return data if isinstance(data, dict) else None


def save_workflow_snapshot(project_id, workflow_ui, workflow_api, *, extra=None) -> dict:
    """Persist workflow snapshot ONLY on explicit Render/Save."""
    pid = _validate_id(project_id, "project_id")
    if workflow_ui is not None and not isinstance(workflow_ui, dict):
        raise ValueError("workflow_ui must be a JSON object.")
    if workflow_api is not None and not isinstance(workflow_api, dict):
        raise ValueError("workflow_api must be a JSON object.")
    if workflow_ui is None and workflow_api is None:
        raise ValueError("workflow_snapshot requires workflow_ui or workflow_api.")
    if extra is not None and not isinstance(extra, dict):
        raise ValueError("workflow_snapshot extra must be a JSON object.")

    with LOCK, studio_db.transaction() as db:
        row = db.execute(
            "SELECT workflow_snapshot_json FROM projects WHERE id = ?", (pid,)
        ).fetchone()
        existing = None
        if row is not None and row["workflow_snapshot_json"]:
            try:
                parsed = json.loads(row["workflow_snapshot_json"])
                if isinstance(parsed, dict):
                    existing = parsed
            except ValueError:
                existing = None
        revision = (existing.get("revision", 0) if isinstance(existing, dict) else 0) + 1
        updated = time.time()
        record = {
            "version": 1,
            "id": pid,
            "revision": revision,
            "updated": updated,
            "workflow_ui": copy.deepcopy(workflow_ui),
            "workflow_api": copy.deepcopy(workflow_api),
        }
        if extra:
            for key, val in extra.items():
                if key not in ("version", "id", "revision", "updated", "workflow_ui", "workflow_api"):
                    record[key] = copy.deepcopy(val)
        encoded = _encode_json(record)
        db.execute(
            """
            INSERT INTO projects
                (id, title, sequence, revision, disk_sig, box_count, duration_s,
                 timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
            VALUES (?, '', '', 0, '', 0, 0.0, '{}', '{}', ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                workflow_snapshot_json = excluded.workflow_snapshot_json
            """,
            (pid, encoded, updated, updated),
        )
        return {"ok": True, "id": pid, "revision": revision, "updated": updated}


def list_projects() -> list[dict]:
    """List saved projects in studio.sqlite3, sorted newest-first by updated timestamp."""
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT p.id, p.title, p.sequence, p.updated, p.revision, p.box_count,
                   (SELECT COUNT(*) FROM project_checkpoints c WHERE c.project_id = p.id) AS checkpoints
            FROM projects p
            WHERE p.revision > 0
            ORDER BY p.updated DESC, p.id ASC
            """
        ).fetchall()
        return [
            {
                "id": row["id"],
                "title": row["title"] or "Untitled project",
                "sequence": row["sequence"] or "",
                "updated": float(row["updated"]),
                "revision": int(row["revision"]),
                "boxes": int(row["box_count"]),
                "checkpoints": int(row["checkpoints"]),
            }
            for row in rows
        ]


def list_projects_by_sequence(sequence: str) -> list[dict]:
    """List non-trashed saved projects matching `sequence` case-insensitively, newest-first."""
    if not isinstance(sequence, str) or not sequence.strip():
        return []
    target_lower = sequence.strip().lower()
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT p.id, p.title, p.sequence, p.updated, p.revision, p.box_count,
                   (SELECT COUNT(*) FROM project_checkpoints c WHERE c.project_id = p.id) AS checkpoints
            FROM projects p
            LEFT JOIN library_meta m ON m.project_key = p.id
            WHERE LOWER(TRIM(p.sequence)) = ?
              AND p.revision > 0
              AND m.trashed_at IS NULL
            ORDER BY p.updated DESC, p.id ASC
            """,
            (target_lower,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "title": row["title"] or "Untitled project",
                "sequence": row["sequence"] or "",
                "updated": float(row["updated"]),
                "revision": int(row["revision"]),
                "boxes": int(row["box_count"]),
                "checkpoints": int(row["checkpoints"]),
            }
            for row in rows
        ]


def find_project_by_sequence(sequence: str) -> str | None:
    """Return an existing non-trashed project_id owning `sequence`, or None."""
    if not isinstance(sequence, str) or not sequence.strip():
        return None
    try:
        validated = store.validate_name(sequence)
    except ValueError:
        return None
    target = os.path.normcase(validated)
    target_lower = validated.strip().lower()
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT p.id, p.sequence, COALESCE(m.archived, 0) AS archived, p.updated
            FROM projects p
            LEFT JOIN library_meta m ON m.project_key = p.id
            WHERE LOWER(TRIM(p.sequence)) = ?
              AND p.revision > 0
              AND m.trashed_at IS NULL
            ORDER BY COALESCE(m.archived, 0) ASC, p.updated DESC, p.id ASC
            """,
            (target_lower,),
        ).fetchall()
        for row in rows:
            seq = row["sequence"]
            if isinstance(seq, str) and seq.strip():
                try:
                    if os.path.normcase(store.validate_name(seq)) == target:
                        return row["id"]
                except ValueError:
                    if os.path.normcase(seq.strip()) == target:
                        return row["id"]
        return None

